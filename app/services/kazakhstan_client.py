"""Client for the 2026 Kazakh legislative election (the Kurultai, all 145
seats, held 23 August 2026 -- already complete/certified). The Kurultai
is a real, brand-new unicameral legislature that replaced the previous
bicameral Parlament (Mazhilis + Senate) under the real constitutional
reform that took effect 1 July 2026.

Real source: English Wikipedia's own "2026 Kazakh legislative election"
page -- confirmed live 2026-09-15. Two real, separately-shaped blocks
are parsed here, same real convention as antigua_client.py:
  - A real {{Election results}} template for the real national party
    summary (party/votes/seats/seat-change) -- this page's own real
    quirk: the real "Against all" ballot option (a real, standard
    post-Soviet ballot choice) is keyed "row8=" here, not "party8=", and
    carries no real seats/seat-change fields of its own (it is a real
    informational vote tally, never a seat-winning choice) -- handled
    here by merging BOTH the "party" and "row" keyed-field buckets, not
    just "party".
  - A real, plain "=== Results by region ===" wikitable (not a
    template) giving a real, individual result for every one of the
    real 20 current top-level administrative divisions (17 regions +
    the 3 cities of republican significance: Astana, Almaty, Shymkent),
    confirmed live -- registered voters, turnout, and real votes/pct
    for the same real 7 parties + "Against all", plus real invalid/
    blank ballots, per division. This table's own final real
    "sortbottom" row is the real nationwide TOTAL (marked with a real
    {{flag|Kazakhstan}} template in its own name cell) -- skipped here,
    never treated as a real 21st region; this module's own real
    national totals come from the {{Election results}} template above
    instead, since a real, so-far-unexplained discrepancy exists
    between that total row's own real Aq Jol figure (548,272) and the
    {{Election results}} template's own real Aq Jol figure (478,083) --
    confirmed live, not a parsing bug on this module's own side; every
    other real party's own two figures agree exactly. Never silently
    "corrected" here -- this module just doesn't use the total row at
    all.

Real, sourced table quirks, confirmed live, not assumed:
  - A cell wrapped in real '''bold''' wikitext marks that row's own real
    plurality party in that division (same real convention as
    antigua_client.py's own by-constituency table).
  - One real division's own name cell is wrapped in a real
    {{Nowrap|...}} template (Qyzylorda Region) -- unwrapped here the
    same way a real {{flag|...}} template is (for the real total row's
    own name cell), before wikilink-stripping.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


PAGE_TITLE = "2026 Kazakh legislative election"

# Real, fixed column order confirmed live against the region table's
# own real header row -- 7 real parties plus the real "Against all"
# ballot option (not a party, but shares the exact same real votes/pct
# column shape in this same real table).
PARTY_CODES = ["ADILET", "AUYL", "RESPUBLICA", "AQJOL", "JSDP", "QHP", "BAYTAQ", "AGAINST_ALL"]


def _unwrap_simple_templates(text: str) -> str:
    """Real {{Nowrap|X}} and {{flag|X}} templates both just wrap a real
    plain X for display purposes here -- resolved to X directly, same
    real "no real semantic content lost" treatment as _strip_wikilink's
    own real {{ill|...}} handling."""
    text = re.sub(r"\{\{Nowrap\|(.*?)\}\}", r"\1", text, flags=re.S)
    text = re.sub(r"\{\{flag\|([^}]+)\}\}", r"\1", text)
    return text


def _strip_wikilink(text: str) -> str:
    text = _unwrap_simple_templates(text)
    text = re.sub(r"\{\{ill\|([^|}]+)\|[^}]*\}\}", r"\1", text)
    text = re.sub(r"\[\[([^|\]]*\|)?([^\]]+)\]\]", r"\2", text)
    text = re.sub(r"''+", "", text)
    return text.strip()


def _extract_template_body(wikitext: str, template_name: str) -> str | None:
    """Same real brace-depth-aware template-body extractor as
    algeria_client.py's/antigua_client.py's own (this page's own real
    {{Election results}} template also nests a real {{bar box}}-style
    sub-template immediately after it -- outside this template's own
    real closing brace, but the real "image=" param here is a real
    plain filename, not a nested template, so this is a defensive
    measure, not a confirmed-necessary one, same as algeria_client's)."""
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
    if not text or text in ("–", "-", "—") or text.lower() == "new":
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
    is_party: bool  # False for the real informational "Against all" row


def parse_national_results(wikitext: str) -> list[PartyResult]:
    """Real national party rows from the page's own real {{Election
    results}} template, each merged by plain numeric index with that
    same real party's own real current leader from the page's own real
    {{Infobox election}} block. That real infobox only carries real
    leader1..leader5 -- the real top 5 parties by real seats -- so QHP
    and Baytaq (both real, but held no real seats) have no real
    leaderN entry here at all; this module leaves them None rather than
    guess (see ingestion/build_kazakhstan_election_results.py's own
    real, individually-sourced fallback for those two)."""
    infobox_body = _extract_template_body(wikitext, "Infobox election")
    infobox_fields = _parse_keyed_fields(infobox_body) if infobox_body else {}
    leaders = infobox_fields.get("leader", {})

    body = _extract_template_body(wikitext, "Election results")
    if not body:
        return []
    fields = _parse_keyed_fields(body)
    party_indices = fields.get("party", {})
    row_indices = fields.get("row", {})
    all_indices = sorted(set(party_indices) | set(row_indices))
    out: list[PartyResult] = []
    for number in all_indices:
        is_party = number in party_indices
        raw_name = party_indices.get(number) or row_indices.get(number)
        name = _strip_wikilink(raw_name)
        leader_raw = leaders.get(number)
        out.append(PartyResult(
            number=number,
            name=name,
            leader=_strip_wikilink(leader_raw) if leader_raw else None,
            votes=_parse_int(fields.get("votes", {}).get(number, "")),
            seats=_parse_int(fields.get("seats", {}).get(number, "")) or 0,
            seat_change=_parse_seat_change(fields.get("sc", {}).get(number, "")),
            is_party=is_party,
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
class RegionResult:
    name: str
    registered_voters: int | None
    turnout_pct: float | None
    party_votes: dict[str, int] = field(default_factory=dict)
    party_pct: dict[str, float] = field(default_factory=dict)
    invalid_blank: int | None = None
    winner: str | None = None


_BY_REGION_SECTION_RE = re.compile(r"===\s*Results by region\s*===(.*?)(?=\n==|\Z)", re.S)
_ATTR_PREFIX_RE = re.compile(r'^(?:\s*[\w-]+\s*=\s*"[^"]*")*\s*\|?\s*')


def _clean_cell(text: str) -> tuple[str, bool]:
    text = text.strip()
    is_bold = text.startswith("'''") and text.endswith("'''") and len(text) > 6
    if is_bold:
        text = text[3:-3].strip()
    return text, is_bold


def _parse_pct(text: str) -> float | None:
    text = text.strip().rstrip("%").strip()
    if not text or text in ("–", "-", "—"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_region_results(wikitext: str) -> list[RegionResult]:
    """Every real one of the real 20 current top-level divisions' own
    real result row from the page's own real "Results by region"
    wikitable (see this module's own docstring) -- the real final
    nationwide "sortbottom" total row is skipped (its own real name
    cell resolves to plain "Kazakhstan", never a real division name)."""
    section_m = _BY_REGION_SECTION_RE.search(wikitext)
    if not section_m:
        return []
    table_m = re.search(r"\{\|(.*?)\n\|\}", section_m.group(1), re.S)
    if not table_m:
        return []

    results: list[RegionResult] = []
    for row_block in re.split(r"\n\|-[^\n]*\n?", table_m.group(1)):
        cells: list[str] = []
        is_data_row = True
        for raw_line in row_block.split("\n"):
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("!") or line.startswith("|+"):
                is_data_row = False
                break
            if not line.startswith("|"):
                continue
            for part in line[1:].split("||"):
                cells.append(part)
        if not is_data_row or len(cells) < 19:
            continue

        first = _ATTR_PREFIX_RE.sub("", cells[0], count=1)
        name = _strip_wikilink(first.strip())
        if not name or name == "Kazakhstan":
            continue

        registered_voters = _parse_int(_ATTR_PREFIX_RE.sub("", cells[1], count=1))
        turnout_pct = _parse_pct(_ATTR_PREFIX_RE.sub("", cells[2], count=1))

        party_votes: dict[str, int] = {}
        party_pct: dict[str, float] = {}
        winner: str | None = None
        for i, code in enumerate(PARTY_CODES):
            votes_raw = _ATTR_PREFIX_RE.sub("", cells[3 + i * 2], count=1)
            pct_raw = _ATTR_PREFIX_RE.sub("", cells[4 + i * 2], count=1)
            votes_text, votes_bold = _clean_cell(votes_raw)
            pct_text, pct_bold = _clean_cell(pct_raw)
            votes = _parse_int(votes_text)
            pct = _parse_pct(pct_text)
            if votes is not None:
                party_votes[code] = votes
            if pct is not None:
                party_pct[code] = pct
            if votes_bold or pct_bold:
                winner = code
        invalid_blank = _parse_int(_ATTR_PREFIX_RE.sub("", cells[19], count=1)) if len(cells) > 19 else None

        results.append(RegionResult(
            name=name, registered_voters=registered_voters, turnout_pct=turnout_pct,
            party_votes=party_votes, party_pct=party_pct, invalid_blank=invalid_blank,
            winner=winner,
        ))
    return results
