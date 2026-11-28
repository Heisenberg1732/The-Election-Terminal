"""Client for the 2026 Antiguan general election (House of Representatives,
all 17 seats, held 30 April 2026 -- already complete/certified).

Real source: English Wikipedia's own "2026 Antiguan general election"
page -- confirmed live 2026-09-15. Two real, separately-shaped blocks
are parsed here:
  - A real {{Election results}} template (same real keyed-param
    convention as morocco_client.py/algeria_client.py) for the real
    national party summary (party/votes/seats/seat-change).
  - A real, plain "=== By constituency ===" wikitable -- NOT a
    template, Wikipedia's own real per-seat results table -- giving a
    real, individual result for every one of the real 17 single-member
    constituencies (votes/pct for each of the real 4 fixed columns:
    ABLP, UPP, BPM, and Ind), confirmed live. This is real, genuine
    sub-national detail this app does NOT have for Morocco's or
    Algeria's own elections -- see ingestion/build_antigua_election_
    results.py's own module docstring for how it's used (and the real,
    separate limitation on the MAP side: no real constituency-boundary
    source exists, only real parish-level boundaries).

Real, sourced table quirks, confirmed live, not assumed:
  - A cell wrapped in real '''bold''' wikitext marks that row's own real
    winning party -- read directly here (bold_party), never re-derived
    by re-finding the real max vote count (a real tie or a real
    Wikipedia formatting slip should surface as a real missing winner,
    not a silently-guessed one).
  - A real "–" (en dash) cell means that party did not contest that
    real constituency at all -- left out of that row's own real
    party_votes/party_pct dicts entirely, never a fabricated real zero.
  - Two of the real 17 constituencies (All Saints East & St. Luke, All
    Saints West) are documented on their own real individual Wikipedia
    articles as spanning MULTIPLE real parishes -- irrelevant to this
    module (it only reads the real per-constituency vote table here),
    but load-bearing for ingestion/build_antigua_election_results.py's
    own real constituency-to-parish aggregation, see that module's own
    docstring.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


PAGE_TITLE = "2026 Antiguan general election"

PARTY_CODES = ["ABLP", "UPP", "BPM", "IND"]


def _strip_wikilink(text: str) -> str:
    text = re.sub(r"\{\{ill\|([^|}]+)\|[^}]*\}\}", r"\1", text)
    text = re.sub(r"\[\[([^|\]]*\|)?([^\]]+)\]\]", r"\2", text)
    text = re.sub(r"''+", "", text)
    return text.strip()


def _extract_template_body(wikitext: str, template_name: str) -> str | None:
    """Same real brace-depth-aware template-body extractor as
    algeria_client.py's own (see that module's own docstring for why a
    naive non-greedy regex isn't safe here either)."""
    start_m = re.search(r"\{\{\s*" + re.escape(template_name), wikitext)
    if not start_m:
        return None
    i = start_m.end()
    depth = 1
    n = len(wikitext)
    while i < n and depth > 0:
        two = wikitext[i:i + 2]
        if two == "{{":
            depth += 1
            i += 2
            continue
        if two == "}}":
            depth -= 1
            i += 2
            continue
        i += 1
    if depth != 0:
        return None
    return wikitext[start_m.end():i - 2]


def _split_template_params(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        two = text[i:i + 2]
        if two in ("{{", "[["):
            depth += 1
            current.append(two)
            i += 2
            continue
        if two in ("}}", "]]"):
            depth = max(0, depth - 1)
            current.append(two)
            i += 2
            continue
        ch = text[i]
        if ch == "|" and depth == 0:
            parts.append("".join(current))
            current = []
            i += 1
            continue
        current.append(ch)
        i += 1
    parts.append("".join(current))
    return parts


_KEYED_FIELD_NAME_RE = re.compile(r"^\s*(\w+?)(\d+)\s*=\s*(.*)$", re.S)


def _parse_keyed_fields(block: str) -> dict[str, dict[int, str]]:
    fields: dict[str, dict[int, str]] = {}
    for param in _split_template_params(block):
        m = _KEYED_FIELD_NAME_RE.match(param)
        if not m:
            continue
        key, idx, value = m.group(1), int(m.group(2)), m.group(3).strip()
        fields.setdefault(key, {})[idx] = value
    return fields


def _parse_int(text: str) -> int | None:
    text = (text or "").strip()
    if not text or text in ("–", "-", "—"):
        return None
    m = re.search(r"-?[\d,]+", text)
    if not m:
        return None
    try:
        return int(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _parse_seat_change(text: str) -> int | None:
    text = (text or "").strip()
    if not text or text in ("–", "-", "—"):
        return None
    text = text.replace("–", "-").replace("—", "-").replace("+", "")
    try:
        return int(text)
    except ValueError:
        return None


@dataclass(frozen=True)
class PartyResult:
    number: int
    name: str
    leader: str | None
    votes: int | None
    seats: int
    seat_change: int | None


def parse_national_results(wikitext: str) -> list[PartyResult]:
    """Real national party rows from the page's own real {{Election
    results}} template, each merged by plain numeric index with that
    same real party's own real current leader from the page's own real
    {{Infobox election}} block (party1=ABLP/party2=UPP/party3=BPM in
    both real blocks here, confirmed live -- unlike Morocco's own page,
    no real numbering mismatch was found between them). The real 4th
    row (Independents) has no real single leader by definition, and no
    real infobox leaderN entry exists for it either -- left None here,
    never a fabricated placeholder name."""
    infobox_body = _extract_template_body(wikitext, "Infobox election")
    infobox_fields = _parse_keyed_fields(infobox_body) if infobox_body else {}
    leaders = infobox_fields.get("leader", {})

    body = _extract_template_body(wikitext, "Election results")
    if not body:
        return []
    fields = _parse_keyed_fields(body)
    party_names = fields.get("party", {})
    out: list[PartyResult] = []
    for number in sorted(party_names):
        name = _strip_wikilink(party_names[number])
        leader_raw = leaders.get(number)
        out.append(PartyResult(
            number=number,
            name=name,
            leader=_strip_wikilink(leader_raw) if leader_raw else None,
            votes=_parse_int(fields.get("votes", {}).get(number, "")),
            seats=_parse_int(fields.get("seats", {}).get(number, "")) or 0,
            seat_change=_parse_seat_change(fields.get("sc", {}).get(number, "")),
        ))
    return out


_ELECTORATE_RE = re.compile(r"\|\s*electorate\s*=\s*(\d+)")
_INVALID_RE = re.compile(r"\|\s*invalid\s*=\s*(\d+)")


def parse_electorate(wikitext: str) -> int | None:
    m = _ELECTORATE_RE.search(wikitext)
    return int(m.group(1)) if m else None


def parse_invalid_votes(wikitext: str) -> int | None:
    m = _INVALID_RE.search(wikitext)
    return int(m.group(1)) if m else None


@dataclass(frozen=True)
class ConstituencyResult:
    name: str
    party_votes: dict[str, int] = field(default_factory=dict)
    party_pct: dict[str, float] = field(default_factory=dict)
    total_votes: int = 0
    winner: str | None = None


_BY_CONSTITUENCY_SECTION_RE = re.compile(r"===\s*By constituency\s*===(.*?)(?=\n==|\Z)", re.S)


def _clean_cell(text: str) -> tuple[str, bool]:
    text = text.strip()
    is_bold = text.startswith("'''") and text.endswith("'''") and len(text) > 6
    if is_bold:
        text = text[3:-3].strip()
    return text, is_bold


def _parse_pct(text: str) -> float | None:
    text = text.strip()
    if not text or text in ("–", "-", "—"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_constituency_results(wikitext: str) -> list[ConstituencyResult]:
    """Every real one of the real 17 constituencies' own real result row
    from the page's own real "By constituency" wikitable (see this
    module's own docstring)."""
    section_m = _BY_CONSTITUENCY_SECTION_RE.search(wikitext)
    if not section_m:
        return []
    table_m = re.search(r"\{\|(.*?)\n\|\}", section_m.group(1), re.S)
    if not table_m:
        return []

    results: list[ConstituencyResult] = []
    for row_block in re.split(r"\n\|-\s*\n?", table_m.group(1)):
        cells: list[str] = []
        is_data_row = True
        for raw_line in row_block.split("\n"):
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("!"):
                is_data_row = False
                break
            if not line.startswith("|"):
                continue
            for part in line[1:].split("||"):
                cells.append(part)
        if not is_data_row or len(cells) < 10:
            continue

        # Strip a real leading `style="..." |` cell-attribute prefix only
        # -- NOT a naive rsplit/split on "|" (the real wikilink itself,
        # e.g. "[[St. George (constituency)|St. George]]", has its own
        # real "|" that a naive split wrongly cut on instead, confirmed
        # live: it silently corrupted several real constituency names
        # into e.g. "St. George]]" before this fix).
        first = re.sub(r'^\s*style="[^"]*"\s*\|\s*', "", cells[0])
        name = _strip_wikilink(first.strip())
        if not name or name.lower() == "total":
            continue

        party_votes: dict[str, int] = {}
        party_pct: dict[str, float] = {}
        winner: str | None = None
        for i, code in enumerate(PARTY_CODES):
            votes_text, votes_bold = _clean_cell(cells[1 + i * 2])
            pct_text, pct_bold = _clean_cell(cells[2 + i * 2])
            votes = _parse_int(votes_text)
            pct = _parse_pct(pct_text)
            if votes is not None:
                party_votes[code] = votes
            if pct is not None:
                party_pct[code] = pct
            if votes_bold or pct_bold:
                winner = code
        total_votes = _parse_int(cells[9]) or 0
        results.append(ConstituencyResult(
            name=name, party_votes=party_votes, party_pct=party_pct,
            total_votes=total_votes, winner=winner,
        ))
    return results
