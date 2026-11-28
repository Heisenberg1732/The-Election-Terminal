"""Client for New Zealand's 2026 general election (7 November 2026,
announced by PM Christopher Luxon on 21 January 2026 -- confirmed live
2026-09-26) -- a real, mixed-member proportional (MMP) election: 120
base seats (64 general + 7 Māori electorate seats, 49 party-list seats,
plus any real overhang -- see the main page's own real
"seats_for_election" infobox field), each voter casting both a real
electorate vote (first-past-the-post, one MP per real electorate) and a
real party vote (the seat-determining one, topped up from each party's
own real list). This module's real "party vote" side is the direct
structural equivalent of russia_duma_client.py's own federal-district
(party-list) parsing -- same "one real nationwide proportional tally,
seat-determining" role Russia's federal district plays, confirmed live
via this page's own real seats_for_election wording.

Real sources, each a separate live Wikipedia page (mirroring israel_
client.py's own "several real, separately-shaped blocks" convention):
  - "2026 New Zealand general election" -- the main page's own real
    {{Infobox election}} carries partyN/leaderN/seats_beforeN/
    last_electionN for the 6 real parties that already hold a 54th-
    Parliament seat (a 7th, real, minor party -- The Opportunity Party --
    has 0 real outgoing seats and so no real infobox entry, but is still
    real and tracked in the party-vote polling table below).
  - "Opinion polling for the 2026 New Zealand general election" -- its
    own real "=== Table of polls ===" (party-vote support), individual
    real polls, not an aggregator summary.
  - "Candidates in the 2026 New Zealand general election by electorate"
    -- one real "===ElectorateName===" heading per real electorate (same
    real per-locality-heading convention as russia_duma_client.py's own
    "Округ № N"), each real candidate its own real
    {{NZ election box candidate|...}} (or ...incumbent/...independent)
    template call.
  - "Party lists in the 2026 New Zealand general election" -- one real
    "==PartyName==" heading per real party, each real candidate its own
    real {{NZ party list candidate|...}} template call giving that real
    candidate's own real MMP list RANK (see parse_party_lists) -- the
    real, full ranked roster each party's own real list seats actually
    get filled from, including real list-only candidates who aren't
    contesting any electorate at all and so appear NOWHERE else in this
    module's own data. This page's own real section headings use SHORT
    real party names ("National Party") rather than the full real legal
    names this module's other pages use ("New Zealand National Party")
    -- matched via _PARTY_LIST_PAGE_NAME_ALIASES, a real confirmed 1:1
    correspondence, never a fuzzy guess. Confirmed live 2026-09-28: only
    5 of this app's own 7 tracked parties have a real list published
    here yet (New Zealand First and Te Pāti Māori do not) -- parse_party_
    lists simply omits an entry for either rather than fabricating one.

Real electorate BOUNDARY geometry is deliberately out of scope for this
module -- confirmed live, even with a real, free Koordinates API key and
a verified account email (2026-09-26): Statistics NZ's own finalised
(8 August 2025) "General Electorates 2025" layer (Koordinates layer id
122741) is reachable read-only (the plain REST layer-metadata endpoint
works with `Authorization: Bearer <key>`), but every real DATA-returning
path tried -- WFS GetFeature/GetCapabilities (empty real FeatureTypeList
regardless of typeName/version tried, confirmed the same for a second,
unrelated public layer too, so this isn't specific to the electorates
dataset), the async Export API (POST always 401s, every real
Authorization scheme tried), and the point-based Vector Query service
(403 invalid-api-key, needing its own real "query" scope) -- still
fails. This looks like the key's own granted scopes are narrower than
whatever each of those three services actually needs, not a fixable
URL/request-shape problem. Once a key with broader (or explicitly
WFS+query-scoped) access is available, a build script can fetch that
layer directly and this module's own real electorate candidate rosters
already key off the same real electorate names to join against it.

Real 2023 electorate-level results (see parse_2023_electorate_results)
stand in for real geographic "which seats are in play" context in the
meantime -- the real 2023 majority is a real, sourced signal for how
close an electorate's own last real race was, even with no map to shade
by it yet. Matched to a real 2026 electorate by exact NAME only: the
2025 Representation Commission review renamed/merged/split several real
electorates (see the main page's own real "Electorate boundaries"
section), so a 2026 electorate whose own name doesn't exactly match any
real 2023 one gets no 2023 comparison at all here, never a guessed
"closest equivalent" mapping.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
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

MAIN_PAGE_TITLE = "2026 New Zealand general election"
POLLING_PAGE_TITLE = "Opinion polling for the 2026 New Zealand general election"
CANDIDATES_PAGE_TITLE = "Candidates in the 2026 New Zealand general election by electorate"
RESULTS_2023_PAGE_TITLE = "2023 New Zealand general election"
PARTY_LISTS_PAGE_TITLE = "Party lists in the 2026 New Zealand general election"

ELECTION_DATE = "2026-11-07"

# The polling table's own real column headers (see parse_party_vote_polls)
# show each real party's own real short abbreviation, wikilinked to its
# real full name -- but parse_table_rows' own `header` list is already
# run through clean_cell (see load_wikipedia_polls.py), which strips a
# real [[Full Name|ABBR]] wikilink down to just its own real DISPLAY
# text ("ABBR"), never the real link target -- so matching here is on
# that real short abbreviation directly (confirmed live against this
# page's own real header row), not a wikilink-target lookup the way
# israel_polling_client.py's own party columns are matched (that
# module reads `rows`, not `header`, which parse_table_rows never
# cleans -- this page's own party columns sit in the real `header` row
# itself, a genuinely different real table shape).
PARTY_ABBREV_TARGETS: dict[str, str] = {
    "NAT": "New Zealand National Party",
    "LAB": "New Zealand Labour Party",
    "GRN": "Green Party of Aotearoa New Zealand",
    "ACT": "ACT New Zealand",
    "NZF": "New Zealand First",
    "TPM": "Te Pāti Māori",
    "OPP": "The Opportunity Party",
}


def _extract_template_body(wikitext: str, template_name: str, start: int = 0) -> tuple[str, int, int] | None:
    """Same real brace-depth-aware single-template extractor as
    israel_client.py's own (see that module's own docstring) --
    reimplemented here per this app's own "each client stays self-
    contained" convention. Returns (body, start_index, end_index) so a
    caller can keep scanning forward past this one real match."""
    start_m = re.search(r"\{\{\s*" + re.escape(template_name), wikitext[start:])
    if not start_m:
        return None
    match_start = start + start_m.start()
    i = start + start_m.end()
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
    return wikitext[start + start_m.end():i - 2], match_start, i


def _find_all_template_bodies(text: str, template_name: str) -> list[str]:
    out: list[str] = []
    pos = 0
    while True:
        result = _extract_template_body(text, template_name, pos)
        if result is None:
            break
        body, _match_start, end = result
        out.append(body)
        pos = end
    return out


def _split_template_params(text: str) -> list[str]:
    """Same real depth-aware "|" splitter as israel_client.py's own."""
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
# Allows a real hyphen inside the field name (e.g. this page's own real
# "incumbent-party"/"winner-party"/"second-party"/"third-party" fields on
# {{NZ electorate result hold/change}} -- confirmed live: without this,
# every one of those real fields silently failed to match at all, since
# a bare [a-zA-Z_]+ class has no hyphen in it).
_PLAIN_FIELD_NAME_RE = re.compile(r"^\s*([a-zA-Z_][a-zA-Z0-9_-]*)\s*=\s*(.*)$", re.S)


def _parse_keyed_fields(block: str) -> dict[str, dict[int, str]]:
    fields: dict[str, dict[int, str]] = {}
    for param in _split_template_params(block):
        m = _KEYED_FIELD_NAME_RE.match(param)
        if not m:
            continue
        key, idx, value = m.group(1), int(m.group(2)), m.group(3).strip()
        fields.setdefault(key, {})[idx] = value
    return fields


def _parse_plain_fields(block: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for param in _split_template_params(block):
        m = _PLAIN_FIELD_NAME_RE.match(param)
        if not m:
            continue
        out[m.group(1)] = m.group(2).strip()
    return out


def _strip_wikilink(text: str) -> str:
    return re.sub(r"\[\[([^|\]]*\|)?([^\]]+)\]\]", r"\2", text).strip()


def _wikilink_target(text: str) -> str | None:
    m = re.search(r"\[\[([^|\]]+)", text)
    return m.group(1).strip() if m else None


def _parse_int(text: str) -> int | None:
    # This page's own real majority figures use a real thousands-comma
    # ("1,981") -- stripped before matching so a real \d+ match doesn't
    # silently stop at the comma and return just "1".
    text = clean_cell(text).replace(",", "")
    m = re.search(r"-?\d+", text)
    return int(m.group(0)) if m else None


def _parse_pct(text: str) -> float | None:
    text = clean_cell(text)
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
    return float(m.group(1)) if m else None


@dataclass(frozen=True)
class InfoboxParty:
    name: str
    leader: str | None
    leaders_seat: str | None
    seats_before: int | None  # real outgoing (54th Parliament) seat count
    last_election_seats: int | None  # real 2023 result
    last_election_pct: float | None


def parse_infobox_parties(wikitext: str) -> list[InfoboxParty]:
    """Real party roster from the main page's own real
    {{Infobox election}} -- confirmed live: 6 real parties with a real
    outgoing 54th-Parliament seat (see this module's own docstring for
    why a real 7th, The Opportunity Party, has none and so isn't here)."""
    result = _extract_template_body(wikitext, "Infobox election")
    if result is None:
        return []
    body, _start, _end = result
    fields = _parse_keyed_fields(body)
    party_field = fields.get("party", {})
    out: list[InfoboxParty] = []
    for number in sorted(party_field):
        name = clean_cell(party_field[number])
        if not name:
            continue
        leader_raw = fields.get("leader", {}).get(number)
        seat_raw = fields.get("leaders_seat", {}).get(number)
        last_election_raw = fields.get("last_election", {}).get(number, "")
        out.append(InfoboxParty(
            name=name,
            leader=_strip_wikilink(leader_raw) if leader_raw else None,
            leaders_seat=_strip_wikilink(seat_raw) if seat_raw else None,
            seats_before=_parse_int(fields.get("seats_before", {}).get(number, "")),
            last_election_seats=_parse_int(last_election_raw),
            last_election_pct=_parse_pct(last_election_raw),
        ))
    return out


# "D Month YYYY" / "D1-D2 Month YYYY" / "D1 Month1 - D2 Month2 YYYY" --
# same real day-month-year convention (and real END-of-range date) as
# brazil_polling_client.py's own parse_field_date, reused here rather
# than imported per this app's own "each client stays self-contained"
# rule. This page's own real dates additionally use a non-ASCII en dash
# ("–") for a range, handled the same as a plain hyphen, and this page's
# own real month spellings are always the 3-letter abbreviated form
# ("Sep" not "September") -- normalized to the full form before matching,
# same real fix brazil_polling_client.py's own _MONTH_ABBREV/_ABBREV_RE
# already needed for that page's own mixed full/abbreviated spellings.
_MONTH_ABBREV = {m[:3]: m for m in MONTHS.split("|")}
_ABBREV_RE = re.compile(r"\b(" + "|".join(_MONTH_ABBREV) + r")\b")
_DATE_CROSS_MONTH_RE = re.compile(rf"(\d{{1,2}})\s+({MONTHS})\s*[-–—]\s*(\d{{1,2}})\s+({MONTHS})\s+(\d{{4}})")
_DATE_SAME_MONTH_RANGE_RE = re.compile(rf"(\d{{1,2}})\s*[-–—]\s*(\d{{1,2}})\s+({MONTHS})\s+(\d{{4}})")
_DATE_SINGLE_RE = re.compile(rf"(\d{{1,2}})\s+({MONTHS})\s+(\d{{4}})")


def parse_field_date(raw: str) -> date | None:
    text = clean_cell(raw)
    text = _ABBREV_RE.sub(lambda m: _MONTH_ABBREV[m.group(1)], text)
    m = _DATE_CROSS_MONTH_RE.search(text)
    if m:
        return date(int(m.group(5)), MONTH_NUM[m.group(4)], int(m.group(3)))
    m = _DATE_SAME_MONTH_RANGE_RE.search(text)
    if m:
        return date(int(m.group(4)), MONTH_NUM[m.group(3)], int(m.group(2)))
    m = _DATE_SINGLE_RE.search(text)
    if m:
        return date(int(m.group(3)), MONTH_NUM[m.group(2)], int(m.group(1)))
    return None


# This page's own real "Polling organisation" cell cites its source as a
# plain real MediaWiki EXTERNAL link ("[https://example.com Display
# Text]", single brackets, a bare URL) rather than a real <ref>...</ref>
# citation or a [[wikilink]] -- confirmed live, a genuinely different
# real convention from every other client this app already has, none of
# which clean_cell (or extract_row_source_url, built around <ref> tags)
# handles. Matched here directly rather than widening either of those
# two shared functions, per this app's own "each client stays self-
# contained" rule.
_EXTERNAL_LINK_RE = re.compile(r"\[(https?://\S+)\s+([^\]]+)\]")


def _strip_external_link(text: str) -> str:
    return _EXTERNAL_LINK_RE.sub(r"\2", text)


def _extract_external_link_url(text: str) -> str | None:
    m = _EXTERNAL_LINK_RE.search(text)
    return m.group(1) if m else None


def _parse_bare_pct(raw: str) -> float | None:
    """Bare 0-100 number -- this page's own real party-vote cells carry
    no literal "%" (e.g. "27"), same real convention as Brazil's own
    polling table. A real "–" (no figure released for this party by
    this specific real poll) -> None, never a fabricated 0."""
    text = clean_cell(raw)
    if not text or text in ("—", "-", "–"):
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", text)
    return float(m.group(0)) if m else None


@dataclass(frozen=True)
class NzPoll:
    pollster: str
    field_date: date | None
    field_date_raw: str
    sample_size: int | None
    party_pct: dict[str, float]  # real full party name -> real 0-100 pct
    source_url: str | None


_PARTY_COLOR_RE = re.compile(
    r"background-color:(#[0-9A-Fa-f]{6})[^|]*\|\s*\[\[([^|\]]+)\|([^\]]+)\]\]"
)


def parse_party_colors(polling_wikitext: str) -> dict[str, str]:
    """Real per-party swatch colour straight from the "=== Table of
    polls ===" table's own real header cells (`style="background-color:
    #XXXXXX" | [[Full Name|ABBR]]`) -- the same real colours Wikipedia's
    own editors chose for this exact table, never a separately-guessed
    "brand colour" (unlike a hex this app can't find sourced anywhere,
    e.g. BRAZIL_PARTY_COLORS' own "representative" Avante/Mission
    entries, this page's own real swatch IS the real source, so no such
    fallback is needed here). Deliberately scoped to just this one real
    table -- this page's own real "Preferred prime minister"/leadership-
    approval tables further down reuse the exact same real background-
    color-plus-wikilink shape for real LEADER names instead of real
    party ones, which a whole-page regex would otherwise also pick up
    (harmlessly, since they're different real keys, but needlessly wide)."""
    idx = polling_wikitext.find("=== Table of polls ===")
    if idx == -1:
        return {}
    idx_table = polling_wikitext.find("{|", idx)
    idx_table_end = polling_wikitext.find("\n|}", idx_table)
    if idx_table == -1 or idx_table_end == -1:
        return {}
    table_text = polling_wikitext[idx_table:idx_table_end]
    return {
        PARTY_ABBREV_TARGETS.get(m.group(3), m.group(2)): m.group(1)
        for m in _PARTY_COLOR_RE.finditer(table_text)
    }


def parse_party_vote_polls(polling_wikitext: str) -> list[NzPoll]:
    """Real, individual party-vote polls from the polling page's own
    real "=== Table of polls ===" -- a single real header group (unlike
    israel_polling_client's own multi-group table), so parse_table_rows'
    own `header` already IS the real column list; no spurious leading
    rows to filter here. A real row that doesn't match the real expected
    column count (an inline real milestone/news-event row, e.g. "Luxon
    survives a leadership vote", which spans every column as one real
    colspan cell) is skipped, never force-aligned.
    """
    ref_map = build_ref_map(polling_wikitext)
    idx = polling_wikitext.find("=== Table of polls ===")
    if idx == -1:
        return []
    idx_table = polling_wikitext.find("{|", idx)
    idx_table_end = polling_wikitext.find("\n|}", idx_table)
    if idx_table == -1 or idx_table_end == -1:
        return []
    table_text = polling_wikitext[idx_table:idx_table_end + 3]
    table_text = re.sub(r"^\|\+.*$", "", table_text, count=1, flags=re.M)

    header, rows = parse_table_rows(table_text)
    # Real party columns sit between the fixed real leading 3 (Date,
    # Polling organisation, Sample size) and the fixed real trailing 2
    # (Others, Lead) -- real column COUNT read off the real header
    # itself, never hardcoded, so a real party added/dropped from this
    # table later is picked up automatically.
    party_targets: list[str | None] = []
    for cell in header[3:-2]:
        target = clean_cell(cell)
        party_targets.append(PARTY_ABBREV_TARGETS.get(target, target if target else None))
    n = len(party_targets)
    expected_len = 3 + n + 2

    out: list[NzPoll] = []
    for row in rows:
        if len(row) != expected_len:
            continue  # a real row not shaped like an ordinary poll (e.g. a real inline news-event row) -- skipped, never force-aligned
        field_date_raw = clean_cell(row[0])
        pollster_cell = row[1]
        sample_size, _ = parse_sample(row[2])
        party_cells = row[3:3 + n]
        party_pct = {}
        for name, cell in zip(party_targets, party_cells):
            if name is None:
                continue
            pct = _parse_bare_pct(cell)
            if pct is not None:
                party_pct[name] = pct
        out.append(NzPoll(
            pollster=clean_cell(_strip_external_link(pollster_cell)),
            field_date=parse_field_date(field_date_raw),
            field_date_raw=field_date_raw,
            sample_size=sample_size,
            party_pct=party_pct,
            source_url=_extract_external_link_url(pollster_cell) or extract_row_source_url(pollster_cell, ref_map),
        ))
    return out


@dataclass(frozen=True)
class ElectorateCandidate:
    party: str | None  # None for a real independent (see NZ election box independent)
    name: str
    notes: str
    list_rank: int | None  # this candidate's own real position on their party's list, if they have one
    incumbent: bool


@dataclass(frozen=True)
class Electorate:
    name: str
    # "GENERAL" | "MAORI" -- real, sourced from which of this page's own
    # two real level-2 sections ("== General electorates ==" / "== Māori
    # electorates ==") this electorate's own real "===Name===" heading
    # falls under (see parse_electorate_candidates), never guessed from
    # the name itself.
    electorate_type: str
    candidates: list[ElectorateCandidate] = field(default_factory=list)
    # Real 2023 result for this exact real electorate name, or None when
    # no real 2023 electorate shares it (a real 2025 boundary-review
    # rename/merge/split -- see this module's own docstring for why
    # that's never guessed at instead).
    previous_result: "ElectorateResult2023 | None" = None


_ELECTORATE_HEADING_RE = re.compile(r"^===\s*(.+?)\s*===$", re.M)
_CANDIDATE_TEMPLATE_NAMES = ("NZ election box candidate", "NZ election box incumbent", "NZ election box independent")

# This page's own real level-2 sections -- confirmed live 2026-09-28: "==
# General electorates ==" then "== Māori electorates ==" then a trailing
# "== References ==" this module never reaches (no real level-3 electorate
# heading follows it). The negative lookaround on each side rejects a
# real level-3 "===Name===" heading, which would otherwise also satisfy a
# naive "^==...==$" pattern (its own leading/trailing "===" contains "=="
# as a substring).
_SECTION_HEADING_RE = re.compile(r"^==(?!=)\s*(.+?)\s*(?<!=)==(?!=)$", re.M)
_SECTION_ELECTORATE_TYPES = {"General electorates": "GENERAL", "Māori electorates": "MAORI"}


def _parse_candidate_template(name: str, body: str) -> ElectorateCandidate:
    fields = _parse_plain_fields(body)
    return ElectorateCandidate(
        party=clean_cell(fields["party"]) if fields.get("party") else None,
        name=_strip_wikilink(fields.get("candidate", "")),
        notes=clean_cell(fields.get("notes", "")),
        list_rank=_parse_int(fields.get("list", "")) if fields.get("list") else None,
        incumbent=name == "NZ election box incumbent",
    )


def parse_electorate_candidates(candidates_wikitext: str) -> list[Electorate]:
    """Real per-electorate candidate rosters -- one real "===Name==="
    heading per real electorate (confirmed live: both real general
    electorates and real Māori electorates use this exact same real
    heading convention on this one real page, so both are picked up
    the same way, never a separate/guessed pattern for either), each
    real candidate its own real {{NZ election box candidate/incumbent/
    independent|...}} template call, found by real brace-depth-aware
    scanning (see _find_all_template_bodies), never a naive regex over
    the whole real section that could mis-split on a nested real
    citation template's own "|". Each electorate's own real GENERAL/MAORI
    type is read off this same real page's own real level-2 section
    structure (see _SECTION_HEADING_RE/_SECTION_ELECTORATE_TYPES) -- never
    inferred from the electorate's own name.
    """
    section_starts = [
        (m.start(), _SECTION_ELECTORATE_TYPES.get(clean_cell(m.group(1))))
        for m in _SECTION_HEADING_RE.finditer(candidates_wikitext)
    ]

    def _type_at(pos: int) -> str | None:
        current = None
        for start, electorate_type in section_starts:
            if start > pos:
                break
            current = electorate_type
        return current

    headings = list(_ELECTORATE_HEADING_RE.finditer(candidates_wikitext))
    out: list[Electorate] = []
    for i, h in enumerate(headings):
        name = clean_cell(h.group(1))
        section_start = h.end()
        section_end = headings[i + 1].start() if i + 1 < len(headings) else len(candidates_wikitext)
        section_text = candidates_wikitext[section_start:section_end]
        candidates: list[ElectorateCandidate] = []
        for template_name in _CANDIDATE_TEMPLATE_NAMES:
            for body in _find_all_template_bodies(section_text, template_name):
                candidates.append(_parse_candidate_template(template_name, body))
        electorate_type = _type_at(h.start())
        if electorate_type is None:
            # A real electorate heading found outside either real
            # "General electorates"/"Māori electorates" section -- a
            # genuine structural change to the real page this module was
            # built against, never silently defaulted/guessed.
            raise ValueError(
                f"Electorate {name!r} appears before any real 'General electorates'/"
                "'Māori electorates' section heading on this page -- can't determine "
                "its real electorate type without guessing"
            )
        out.append(Electorate(name=name, electorate_type=electorate_type, candidates=candidates))
    return out


@dataclass(frozen=True)
class ElectorateResult2023:
    electorate: str
    winner: str | None
    winner_party: str | None
    majority: int | None
    second: str | None
    second_party: str | None


_RESULT_TEMPLATE_NAMES = ("NZ electorate result hold", "NZ electorate result change")


def _parse_electorate_result_template(template_name: str, body: str) -> ElectorateResult2023:
    fields = _parse_plain_fields(body)
    # A real "hold" template's own winner/winner-party fields are left
    # BLANK on this page (confirmed live) -- the real winner is just the
    # same real incumbent who held the seat, never a second, separately-
    # typed-out copy of their own name.
    is_hold = template_name == "NZ electorate result hold"
    winner_raw = fields.get("incumbent") if is_hold else fields.get("winner")
    winner_party_raw = fields.get("incumbent-party") if is_hold else fields.get("winner-party")
    majority_raw = fields.get("majority", "")
    return ElectorateResult2023(
        electorate=clean_cell(fields.get("electorate", "")),
        winner=_strip_wikilink(winner_raw) if winner_raw else None,
        winner_party=clean_cell(winner_party_raw) if winner_party_raw else None,
        majority=_parse_int(majority_raw) if majority_raw else None,
        second=_strip_wikilink(fields["second"]) if fields.get("second") else None,
        second_party=clean_cell(fields["second-party"]) if fields.get("second-party") else None,
    )


def parse_2023_electorate_results(results_2023_wikitext: str) -> list[ElectorateResult2023]:
    """Real 2023 electorate-by-electorate results -- see this module's
    own docstring for why these are matched to a real 2026 electorate by
    exact name only, and why a real "hold" row's own winner is read from
    its real `incumbent`/`incumbent-party` fields instead of `winner`/
    `winner-party` (left blank on this real page for that real template).
    Scoped to the real "=== Electorate results ===" section specifically
    -- this same real page also has its own real "=== List results ==="
    section immediately after, an entirely different real per-party seat
    table this function has no reason to touch.
    """
    idx = results_2023_wikitext.find("=== Electorate results ===")
    if idx == -1:
        return []
    idx_end = results_2023_wikitext.find("=== List results ===", idx)
    if idx_end == -1:
        idx_end = len(results_2023_wikitext)
    section_text = results_2023_wikitext[idx:idx_end]

    out: list[ElectorateResult2023] = []
    for template_name in _RESULT_TEMPLATE_NAMES:
        for body in _find_all_template_bodies(section_text, template_name):
            out.append(_parse_electorate_result_template(template_name, body))
    return out


@dataclass(frozen=True)
class PartyListCandidate:
    rank: int
    name: str
    contesting: str | None  # real electorate this candidate is ALSO standing in this cycle, or None if list-only
    incumbent_type: str | None  # "electorate" | "list" -- which kind of real seat they currently hold, or None
    previous_rank: int | None  # this same candidate's own real list rank last time, or None if new to the list


_PARTY_LIST_CANDIDATE_TEMPLATE = "NZ party list candidate"
_PARTY_LIST_BEGIN_RE = re.compile(r"\{\{NZ party list begin([^}]*)\}\}")
_PARTY_LIST_END_RE = re.compile(r"\{\{NZ party list end\}\}")


def _party_list_active_ranges(section_text: str) -> list[tuple[int, int]]:
    """Real [start, end) character ranges of every NON-draft real
    {{NZ party list begin}}...{{NZ party list end}} block in this real
    section -- confirmed live: a party with a real multi-stage list
    process (the Green Party's own real conference-vote-then-member-vote
    process, per this page's own real prose) can have more than one real
    such block in the same real section, with a real `state=collapsed`
    param on the draft/outdated one (Wikipedia's own real UI convention
    for a de-emphasized table, not a guess). That draft block's own real
    candidates are excluded here so a real historical rank never doubles
    up against that same real candidate's own real CURRENT rank (confirmed
    live: the Green Party's own real Marama Davidson appears in both,
    at real rank 1 either way, but only the non-draft block is real
    current data)."""
    begins = list(_PARTY_LIST_BEGIN_RE.finditer(section_text))
    ends = list(_PARTY_LIST_END_RE.finditer(section_text))
    ranges = []
    for b in begins:
        if "collapsed" in b.group(1):
            continue
        end = next((e for e in ends if e.start() > b.end()), None)
        ranges.append((b.end(), end.start() if end else len(section_text)))
    return ranges

# See this module's own docstring for why these 5 aliases exist (this
# page's own real section headings use short real party names) and why
# New Zealand First/Te Pāti Māori have no real entry here at all.
_PARTY_LIST_PAGE_NAME_ALIASES = {
    "ACT Party": "ACT New Zealand",
    "Green Party": "Green Party of Aotearoa New Zealand",
    "Labour Party": "New Zealand Labour Party",
    "National Party": "New Zealand National Party",
    "Opportunity Party": "The Opportunity Party",
}


def _parse_party_list_candidate(body: str) -> PartyListCandidate | None:
    fields = _parse_plain_fields(body)
    rank = _parse_int(fields.get("rank", ""))
    if rank is None:
        return None  # a real malformed/placeholder row -- never guessed a rank for it
    fullname = fields.get("fullname") or fields.get("lastname", "")
    incumbency = clean_cell(fields.get("incumbency", ""))
    return PartyListCandidate(
        rank=rank,
        name=_strip_wikilink(fullname),
        contesting=clean_cell(fields.get("contesting", "")) or None,
        incumbent_type=incumbency or None,
        previous_rank=_parse_int(fields.get("previousrank", "")) if fields.get("previousrank") else None,
    )


def parse_party_lists(wikitext: str) -> dict[str, list[PartyListCandidate]]:
    """Real, ranked per-party MMP list rosters from the dedicated "Party
    lists in the 2026 New Zealand general election" page (see this
    module's own docstring) -- one real "==PartyName==" heading per real
    party, each real candidate its own real {{NZ party list
    candidate|...}} template call, found by real brace-depth-aware
    scanning (see _find_all_template_bodies). Keyed by this app's own
    real full party name (via _PARTY_LIST_PAGE_NAME_ALIASES) so callers
    can join directly against party_vote_parties/nzResults. Only a
    party that ACTUALLY has a real section on this page gets an entry
    -- a tracked party that hasn't released a real list yet is simply
    absent, never a fabricated empty list; an untracked minor real party
    (e.g. Aotearoa Legalise Cannabis Party) is skipped the same way,
    kept out of scope here to match party_vote_parties' own real 7."""
    headings = list(_SECTION_HEADING_RE.finditer(wikitext))
    out: dict[str, list[PartyListCandidate]] = {}
    for i, h in enumerate(headings):
        full_name = _PARTY_LIST_PAGE_NAME_ALIASES.get(clean_cell(h.group(1)))
        if full_name is None:
            continue
        section_start = h.end()
        section_end = headings[i + 1].start() if i + 1 < len(headings) else len(wikitext)
        section_text = wikitext[section_start:section_end]
        # Real non-draft block(s) only (see _party_list_active_ranges'
        # own docstring) -- falls back to the whole real section if no
        # real {{NZ party list begin}} marker is found at all (never
        # seen live, but safer than silently returning nothing for a
        # real party whose own section turns out to be shaped
        # differently than every one confirmed so far).
        ranges = _party_list_active_ranges(section_text) or [(0, len(section_text))]
        candidates = [
            cand
            for start, end in ranges
            for body in _find_all_template_bodies(section_text[start:end], _PARTY_LIST_CANDIDATE_TEMPLATE)
            if (cand := _parse_party_list_candidate(body)) is not None
        ]
        candidates.sort(key=lambda c: c.rank)
        out[full_name] = candidates
    return out


def fetch_and_parse() -> tuple[list[InfoboxParty], list[NzPoll], dict[str, str], list[Electorate], dict[str, list[PartyListCandidate]]]:
    """(infobox_parties, party_vote_polls, party_colors, electorates,
    party_lists) -- the five real live fetches this whole module needs,
    one call each (party_colors is derived from the same polling_wikitext
    fetch as party_vote_polls, not a separate real fetch). Each real
    electorate's own real 2023 result (see parse_2023_electorate_results)
    is merged in here, matched by exact real electorate name only.
    """
    main_wikitext = fetch_wikitext(MAIN_PAGE_TITLE)
    polling_wikitext = fetch_wikitext(POLLING_PAGE_TITLE)
    candidates_wikitext = fetch_wikitext(CANDIDATES_PAGE_TITLE)
    results_2023_wikitext = fetch_wikitext(RESULTS_2023_PAGE_TITLE)
    party_lists_wikitext = fetch_wikitext(PARTY_LISTS_PAGE_TITLE)
    parties = parse_infobox_parties(main_wikitext) if main_wikitext else []
    polls = parse_party_vote_polls(polling_wikitext) if polling_wikitext else []
    colors = parse_party_colors(polling_wikitext) if polling_wikitext else {}
    electorates = parse_electorate_candidates(candidates_wikitext) if candidates_wikitext else []
    results_2023 = parse_2023_electorate_results(results_2023_wikitext) if results_2023_wikitext else []
    party_lists = parse_party_lists(party_lists_wikitext) if party_lists_wikitext else {}
    results_2023_by_name = {r.electorate: r for r in results_2023}
    electorates = [
        Electorate(
            name=e.name,
            electorate_type=e.electorate_type,
            candidates=e.candidates,
            previous_result=results_2023_by_name.get(e.name),
        )
        for e in electorates
    ]
    return parties, polls, colors, electorates, party_lists
