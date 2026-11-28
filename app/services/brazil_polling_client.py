"""Client for real, sourced pre-election polling for Brazil's 2026
presidential election (first round October 4; second round, if needed,
October 25 -- see brazil_client.py's own module docstring for the real
election-night results side of this, which this module has nothing to do
with: TSE has published no real vote yet, only real, live PRE-election
polls).

Real source: English Wikipedia's own "Opinion polling for the 2026
Brazilian presidential election" page -- confirmed live 2026-09-25,
carrying real individual polls (not just aggregator summaries) with real
field dates into the low-to-mid September 2026 range. Reuses this app's
own shared Wikipedia table-parsing primitives (parse_table_rows,
clean_cell, extract_row_source_url, build_ref_map, parse_sample) from
ingestion/load_wikipedia_polls.py -- never its DB-writing/Race-matching
half, which is US-Race-specific and has no equivalent here (there is no
Brazilian Race row, same real reason brazil_client.py itself gives).

Real, sourced table-structure complications this module handles, confirmed
live, not assumed:
  - The real "== First round ==" / "=== 2026 === / ==== Aug-Oct (Campaign
    period) ====" table's own real header is THREE separate stacked
    "!"-groups (column labels, then real candidate wikilinks, then
    real party-colour swatches) sharing one visual table header via
    rowspan/colspan -- parse_table_rows has no concept of a multi-row
    header (it only ever treats the FIRST flushed group as `header`), so
    the second and third real "!"-groups land in its own `rows` list as
    two spurious leading "rows" that are not real polls at all. Detected
    here by real content shape (a row whose own first cell contains a
    real "[[" wikilink is the real candidate-name row, captured once for
    real column order/count then discarded; a row that cleans to entirely
    empty cells is the real colour-swatch row) rather than by a fragile
    fixed row-index guess.
  - The real "== Second round ==" table's own real data rows are NOT
    uniform width: a single real pollster's own row-group tests several
    real hypothetical Lula-vs-X runoff matchups at once (Lula vs
    Bolsonaro, vs Caiado, vs Zema, ...), sharing ONE real Pollster/
    Polling-period/Margin/Sample/Link via real wikitext `rowspan="5"` --
    so only the group's own FIRST real row has all 13 real cells; every
    real continuation row underneath has only the 8 real cells rowspan
    doesn't cover (see _parse_data_rows's own real ROUND2_CONTINUATION_
    LEN handling). Never guessed at: a row matching neither real expected
    width is skipped, not force-aligned.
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

PAGE_TITLE = "Opinion polling for the 2026 Brazilian presidential election"

# Real wikilink target (this page's own real party-affiliated candidate
# link) -> this app's own BRAZIL_CANDIDATES key (see map_app.js) -- a
# poll table's own real DISPLAY text can differ from a candidate's real
# full name (e.g. "F. Bolsonaro" for "Flávio Bolsonaro"), so matching is
# always on the real link TARGET, same convention as morocco_client.py's
# own _wikilink_target.
CANDIDATE_WIKILINK_TARGETS: dict[str, str] = {
    "Luiz Inácio Lula da Silva": "Lula",
    "Flávio Bolsonaro": "Bolsonaro",
    "Ronaldo Caiado": "Caiado",
    "Romeu Zema": "Zema",
    "Renan Santos": "Santos",
    "Augusto Cury": "Cury",
}


def _wikilink_target(text: str) -> str | None:
    m = re.search(r"\[\[([^|\]]+)", text)
    return m.group(1).strip() if m else None


# "D Month YYYY" (day-month-year -- this page's own real convention, NOT
# load_wikipedia_polls.parse_field_end_date's US "Month D, YYYY" order),
# a real range takes its own real END date, same convention as that
# function. Checked cross-month first (a same-month regex would also
# wrongly partial-match the leading day of a cross-month range).
# The year is optional: the 2026 tables write "3 Oct" / "30 Sep–3 Oct" with no
# year (the section heading carries it), so parse_field_date takes a
# default_year for those.
_DATE_CROSS_MONTH_RE = re.compile(rf"(\d{{1,2}})\s+({MONTHS})\s*[-–—]\s*(\d{{1,2}})\s+({MONTHS})(?:\s+(\d{{4}}))?")
_DATE_SAME_MONTH_RANGE_RE = re.compile(rf"(\d{{1,2}})\s*[-–—]\s*(\d{{1,2}})\s+({MONTHS})(?:\s+(\d{{4}}))?")
_DATE_SINGLE_RE = re.compile(rf"(\d{{1,2}})\s+({MONTHS})(?:\s+(\d{{4}}))?")
# This page's own real abbreviated month spellings ("Sep" not "September")
# alongside full ones -- both real, live forms confirmed present.
_MONTH_ABBREV = {m[:3]: m for m in MONTHS.split("|")}
_ABBREV_RE = re.compile(r"\b(" + "|".join(_MONTH_ABBREV) + r")\b")


def parse_field_date(raw: str, default_year: int = 2026) -> date | None:
    """A range takes its END date. A date with no year uses default_year."""
    text = clean_cell(raw)
    text = _ABBREV_RE.sub(lambda m: _MONTH_ABBREV[m.group(1)], text)
    try:
        m = _DATE_CROSS_MONTH_RE.search(text)
        if m:
            return date(int(m.group(5) or default_year), MONTH_NUM[m.group(4)], int(m.group(3)))
        m = _DATE_SAME_MONTH_RANGE_RE.search(text)
        if m:
            return date(int(m.group(4) or default_year), MONTH_NUM[m.group(3)], int(m.group(2)))
        m = _DATE_SINGLE_RE.search(text)
        if m:
            return date(int(m.group(3) or default_year), MONTH_NUM[m.group(2)], int(m.group(1)))
    except ValueError:
        return None
    return None


def _parse_bare_pct(raw: str) -> float | None:
    """Bare 0-100 number -- NOT load_wikipedia_polls.parse_pct, which
    requires a literal "%" this page's own real candidate-share cells
    never carry (e.g. "38.9"). Matches brazil_client.py's own real 0-100
    vote_pct scale. A real {{NA}}/{{n/a}}/em-dash cell (this candidate
    wasn't covered by, or hadn't declared for, that specific real poll)
    -> None, never a fabricated 0."""
    text = clean_cell(raw)
    if not text or text.lower() in ("—", "-", "n/a", "na"):
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", text)
    return float(m.group(0)) if m else None


@dataclass(frozen=True)
class BrazilPoll:
    pollster: str
    field_date: date | None
    field_date_raw: str
    sample_size: int | None
    candidate_pct: dict[str, float]  # BRAZIL_CANDIDATES key -> real 0-100 pct
    blank_null_undecided_pct: float | None
    margin_of_error: str | None
    source_url: str | None


def _extract_section_table(wikitext: str, heading: str, start_after: int = 0) -> str | None:
    idx = wikitext.find(heading, start_after)
    if idx == -1:
        return None
    idx_table = wikitext.find("{|", idx)
    idx_table_end = wikitext.find("\n|}", idx_table)
    if idx_table == -1 or idx_table_end == -1:
        return None
    return wikitext[idx_table:idx_table_end + 3]


def _candidate_order(rows: list[list[str]]) -> tuple[list[str], list[list[str]]]:
    """Pulls the real candidate-wikilink header row out of `rows` (see
    this module's own docstring for why it lands there instead of in
    `header`), returning (ordered BRAZIL_CANDIDATES keys, remaining rows
    with both real header-remnant rows -- candidate names AND colour
    swatches -- dropped)."""
    candidate_keys: list[str | None] = []
    remaining: list[list[str]] = []
    found_candidate_row = False
    for row in rows:
        cleaned = [clean_cell(c) for c in row]
        if not any(cleaned):
            continue  # real colour-swatch header remnant -- every cell empty
        if not found_candidate_row and row and _wikilink_target(row[0]) is not None:
            found_candidate_row = True
            for cell in row:
                target = _wikilink_target(cell)
                # A candidate this app doesn't track (the Jan-Aug tables list
                # many who never ran, e.g. Tarcisio, Ratinho Junior) keeps its
                # column position but is ignored: None, never guessed at.
                candidate_keys.append(CANDIDATE_WIKILINK_TARGETS.get(target) if target else None)
            continue
        remaining.append(row)
    return candidate_keys, remaining


def _parse_data_rows(
    rows: list[list[str]], candidate_keys: list[str | None], ref_map: dict[str, str], has_others_column: bool,
) -> list[BrazilPoll]:
    n = len(candidate_keys)
    # Real full-row layout: Pollster, Polling period, N candidates,
    # [Others (first round only)], Blank/Null/Undec, Margin of error,
    # Sample size, Lead, Link.
    full_len = 2 + n + (1 if has_others_column else 0) + 1 + 1 + 1 + 1 + 1
    # Real rowspan-continuation row (second round only -- see module
    # docstring): N candidates, Blank/Null/Undec, Lead only (Lead itself
    # unused here -- always re-derivable from candidate_pct).
    continuation_len = n + 1 + 1

    out: list[BrazilPoll] = []
    pending_leading: tuple[str, str] | None = None
    pending_trailing: tuple[str | None, int | None, str | None] | None = None
    for row in rows:
        if len(row) == full_len:
            pollster = clean_cell(row[0])
            field_date_raw = clean_cell(row[1])
            cand_cells = row[2:2 + n]
            idx = 2 + n
            if has_others_column:
                idx += 1  # "Others" real column carried in the source, not surfaced per-candidate here
            blank_cell = row[idx]
            margin_cell = clean_cell(row[idx + 1])
            sample_size, _ = parse_sample(row[idx + 2])
            link_cell = row[idx + 4]
            source_url = extract_row_source_url(link_cell, ref_map)
            pending_leading = (pollster, field_date_raw)
            pending_trailing = (margin_cell, sample_size, source_url)
        elif len(row) == continuation_len and pending_leading is not None and pending_trailing is not None:
            pollster, field_date_raw = pending_leading
            cand_cells = row[:n]
            blank_cell = row[n]
            margin_cell, sample_size, source_url = pending_trailing
        else:
            continue  # real row matching neither expected shape -- skipped, never force-aligned

        candidate_pct: dict[str, float] = {}
        for key, cell in zip(candidate_keys, cand_cells):
            if key is None:
                continue
            pct = _parse_bare_pct(cell)
            if pct is not None:
                candidate_pct[key] = pct
        if pollster.strip().lower() in ("results", "valid votes", "total votes"):
            continue  # the actual election result row, not a poll
        out.append(BrazilPoll(
            pollster=pollster,
            field_date=parse_field_date(field_date_raw),
            field_date_raw=field_date_raw,
            sample_size=sample_size,
            candidate_pct=candidate_pct,
            blank_null_undecided_pct=_parse_bare_pct(blank_cell),
            margin_of_error=margin_cell or None,
            source_url=source_url,
        ))
    return out


ROUND1_SECTIONS = ["Aug–Oct (Campaign period)", "Apr–Aug", "Jan–Mar"]
ROUND2_SECTIONS = ["October (after 1st round)", "Aug–Oct (Campaign period)", "Apr–Aug", "Jan–Mar"]


def _round_start(wikitext: str, name: str) -> int:
    m = re.search(rf"^==\s*{name}\s*==\s*$", wikitext, re.M)
    return m.start() if m else -1


def _parse_round(wikitext: str, round_name: str, sections: list[str], has_others_column: bool) -> list[BrazilPoll]:
    """Every 2026 table of one round (the 2025 tables use another header
    layout and predate the field, so they are left out). A poll that
    appears under two sections is kept once."""
    start = _round_start(wikitext, round_name)
    if start == -1:
        return []
    ref_map = build_ref_map(wikitext)
    out: list[BrazilPoll] = []
    seen: set[tuple] = set()
    for section in sections:
        table_text = _extract_section_table(wikitext, f"==== {section} ====", start)
        if table_text is None:
            continue
        _header, rows = parse_table_rows(table_text)
        candidate_keys, rows = _candidate_order(rows)
        # Round 2's first-round-style "Others" column only exists in round 1.
        for poll in _parse_data_rows(rows, candidate_keys, ref_map, has_others_column):
            key = (poll.pollster, poll.field_date_raw, tuple(sorted(poll.candidate_pct.items())))
            if key not in seen:
                seen.add(key)
                out.append(poll)
    return out


def parse_first_round_polls(wikitext: str) -> list[BrazilPoll]:
    """Real, individual first-round polls across 2026 (Jan-Oct) -- the actual
    election result row is skipped."""
    return _parse_round(wikitext, "First round", ROUND1_SECTIONS, has_others_column=True)


def parse_second_round_polls(wikitext: str) -> list[BrazilPoll]:
    """Real, individual second-round (runoff) polls across 2026, one entry
    per hypothetical matchup (see the module docstring for the rowspan
    continuation rows); the builder keeps only Lula vs. Flavio Bolsonaro."""
    return _parse_round(wikitext, "Second round", ROUND2_SECTIONS, has_others_column=False)


def fetch_and_parse() -> tuple[list[BrazilPoll], list[BrazilPoll]]:
    """(first_round_polls, second_round_polls) -- the one real live fetch
    both real tables are parsed from."""
    wikitext = fetch_wikitext(PAGE_TITLE)
    if wikitext is None:
        return [], []
    return parse_first_round_polls(wikitext), parse_second_round_polls(wikitext)
