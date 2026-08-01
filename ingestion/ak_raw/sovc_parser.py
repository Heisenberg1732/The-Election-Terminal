"""Parser for Alaska Division of Elections "Statement of Vote" (SOVC)
per-house-district PDFs (2002, 2004, 2006, 2008, 2010 general elections).

These PDFs lay out one or more office "blocks" per page. Each block has a
rotated (vertically printed) header of metadata labels (Voters Reg., Cards
Cast, Turnout %, Times Counted, Votes Total -- the exact set varies by
year/position) followed by one header line per candidate: a
"(PARTY)"-shaped line, then 1-3 more lines for the candidate's name, then
finally "Votes"/"Write-In" for the write-in column. pdfplumber extracts
this rotated text as ONE LINE PER GLYPH-RUN, each line reversed
character-by-character (but lines still appear top-to-bottom in true
reading order) -- e.g. the true header "DORE, JIM (AI)" comes out as three
separate lines ")IA(", "MIJ", ",EROD" in that top-to-bottom order.

Key trick used here: we don't need candidate names, only PARTY per
candidate column, in column order. A "party token" line -- one that
reversed matches "(XXX)" -- appears exactly once per candidate, in the
same top-to-bottom order as that candidate's vote column left-to-right in
the data rows below. So we can recover [party_for_col_1, party_for_col_2,
...] for an office purely by collecting party-token lines between the
previous office marker (or page start) and this office's name marker,
without ever parsing the candidate's name.

Each physical data row (one per precinct/absentee-category/subtotal) then
has, per office in left-to-right block order, some number of metadata
numeric fields (count varies: 2, 3, 5, or 6 depending on year/position,
and independently per office on a multi-office page -- we never assume a
fixed count) followed by exactly len(parties)+1 vote fields (one per
candidate + one write-in). Because metadata-field counts vary
per-office and aren't discoverable ahead of time, we don't try to skip
over them positionally. Instead we exploit an invariant that always
holds: the metadata field immediately before an office's candidate block
is that office's own "Total Votes", which by definition equals
sum(candidate votes) + write-in votes. Scanning each office's token
window left-to-right for the first run of len(parties)+1 values whose
sum matches the token right before it locates the office's true column
boundaries regardless of metadata layout. (An earlier version of this
parser instead consumed tokens right-to-left assuming zero gap between
offices, which silently misattributed values whenever a target office
wasn't the last one on its page -- caught by cross-checking district
sums against the statewide totals printed in each year's summary
report.)

The LAST data row on the page that contains an office is that office's
district-wide "Total" row (verified by hand against known 2002/2004/2006/
2008/2010 AK results before writing this module).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import pdfplumber

PARTY_TOKEN_RE = re.compile(r"^\)[A-Za-z\.]+\($")
OFFICE_MARKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9 /\.\-]{2,50}$")
# Metadata label lines that are fully uppercase and could otherwise be
# mistaken for an office marker if they ever showed up between two party
# tokens (they never should, but guard anyway).
NON_OFFICE_ALLCAPS = {"TURN OUT"}


@dataclass
class OfficeBlock:
    name: str
    parties: list[str]


_PARTY_TOKEN_SEARCH_RE = re.compile(r"\)([A-Za-z\.]+)\(")


def _party_tokens_in_line(line: str) -> list[str]:
    """Find every "(PARTY)"-shaped (reversed: ")YTRAP(") chunk in a line.

    Normally a line is *exactly* one such token, but pdfplumber
    occasionally merges two adjacent rotated-text runs onto one line
    (e.g. a candidate's name-remainder immediately followed by the next
    candidate's party token, observed in some 2010 SOVC PDFs like
    "llewdaerT/llenraP )BIL("). Scanning for the pattern anywhere in the
    line -- rather than requiring the whole line to match -- recovers the
    party token in both cases without needing candidate names at all.
    """
    return [m[::-1].upper() for m in _PARTY_TOKEN_SEARCH_RE.findall(line)]


def _find_office_blocks(lines: list[str]) -> tuple[list[OfficeBlock], int]:
    """Scan a page's lines top-to-bottom, return (office_blocks, index of
    line right after the last office marker == start of data rows).

    Office markers are identified structurally, not by matching known
    office-name strings: every office's rotated header ends with two
    fixed lines -- 'setoV' then 'nI-etirW' (reversed "Votes"/"Write-In")
    -- and the very next non-empty line is that office's name. This is
    robust against all-caps candidate-name fragments (e.g. "MIJ" for
    "JIM") that would otherwise be mistaken for an office marker by a
    naive all-caps regex.
    """
    blocks: list[OfficeBlock] = []
    current_parties: list[str] = []
    last_marker_idx = -1
    i = 0
    while i < len(lines):
        line = lines[i]
        parties_found = _party_tokens_in_line(line)
        if parties_found:
            current_parties.extend(parties_found)
            i += 1
            continue
        if (
            current_parties
            and line == "setoV"
            and i + 2 < len(lines)
            and lines[i + 1] == "nI-etirW"
        ):
            marker_line = lines[i + 2]
            blocks.append(OfficeBlock(name=marker_line, parties=current_parties))
            current_parties = []
            last_marker_idx = i + 2
            i += 3
            continue
        i += 1
    return blocks, last_marker_idx


_NUMERIC_ROW_RE = re.compile(r"^[\d\.%\-\s,]+$")


def _find_pages_with_marker(pdf, markers: set[str]) -> list[int]:
    pages = []
    for i, pg in enumerate(pdf.pages):
        text = pg.extract_text() or ""
        page_lines = {l.strip() for l in text.split("\n")}
        if page_lines & markers:
            pages.append(i)
    return pages


def extract_office_total(pdf_path: str, markers: set[str]) -> dict | None:
    """Return {'office_name':..., 'parties': [...], 'votes': [...]} for the
    target office's district-wide Total row, or None if not found on any
    page of this PDF."""
    with pdfplumber.open(pdf_path) as pdf:
        target_pages = _find_pages_with_marker(pdf, markers)
        if not target_pages:
            return None
        page_idx = max(target_pages)
        text = pdf.pages[page_idx].extract_text() or ""
        raw_lines = [l.strip() for l in text.split("\n") if l.strip()]

        blocks, last_marker_idx = _find_office_blocks(raw_lines)
        if not blocks:
            return None

        data_lines = raw_lines[last_marker_idx + 1 :]
        data_rows = [l for l in data_lines if _NUMERIC_ROW_RE.match(l)]
        if not data_rows:
            return None
        last_row = data_rows[-1]
        tokens = last_row.split()

        segments = _locate_office_segments(tokens, blocks)
        if segments is None:
            return None

        for blk in blocks:
            if blk.name in markers or blk.name.strip() in markers:
                seg = segments[blk.name]
                votes = [int(x.replace(",", "")) for x in seg]
                return {
                    "office_name": blk.name,
                    "parties": blk.parties,
                    "candidate_votes": votes[:-1],
                    "writein_votes": votes[-1],
                }
    return None


def _to_int(tok: str) -> int | None:
    try:
        return int(tok.replace(",", ""))
    except ValueError:
        return None


def _locate_office_segments(tokens: list[str], blocks: list[OfficeBlock]) -> dict[str, list[str]] | None:
    """Locate each office's [candidate1..candidateN, write-in] token
    segment within a data row's whitespace-split tokens, processing
    offices LEFT TO RIGHT.

    We can't assume a fixed number of metadata fields (RegVoters, Cards
    Cast, Turnout %, Times Counted, Total Votes -- the exact set varies by
    year and by whether the office is first on the page) between one
    office's candidate block and the next office's. Instead we rely on an
    invariant that always holds regardless of metadata layout: the
    metadata field *immediately preceding* an office's candidate block is
    always that office's own "Total Votes", which by definition equals
    sum(candidate votes) + write-in votes for that office. We scan
    forward for the first token run of the right length whose sum matches
    the token right before it.
    """
    segments: dict[str, list[str]] = {}
    search_from = 0
    for blk in blocks:
        n = len(blk.parties) + 1
        found_start = None
        for start in range(search_from, len(tokens) - n + 1):
            cand_ints = [_to_int(t) for t in tokens[start : start + n]]
            if any(v is None for v in cand_ints):
                continue
            total = sum(cand_ints)
            if total <= 0:
                continue
            if start == 0:
                continue  # every office has at least one metadata field before it
            prev_val = _to_int(tokens[start - 1])
            if prev_val == total:
                found_start = start
                break
        if found_start is None:
            return None
        segments[blk.name] = tokens[found_start : found_start + n]
        search_from = found_start + n
    return segments


def classify_votes(parties: list[str], candidate_votes: list[int], writein_votes: int) -> tuple[int, int, int]:
    """Return (rep_votes, dem_votes, other_votes)."""
    rep = dem = other = 0
    for p, v in zip(parties, candidate_votes):
        if p == "REP":
            rep += v
        elif p == "DEM":
            dem += v
        else:
            other += v
    other += writein_votes
    return rep, dem, other
