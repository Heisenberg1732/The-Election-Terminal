"""Client for the 2026 Israeli legislative (Knesset) election, held 27
October 2026 to elect all 120 members of the 26th Knesset.

Real, confirmed electoral system fact this whole module is built around:
Israel elects its Knesset by closed-list proportional representation in
a SINGLE NATIONWIDE CONSTITUENCY -- there is no real electoral-district
system at all (confirmed live, e.g. Israel Democracy Institute's own
"Knesset 101" explainer). Every one of the 120 seats is allocated from
one real nationwide vote tally against a real 3.25% threshold, never by
any geographic subdivision. This module (and ingestion/build_israel_
election_results.py, which consumes it) never treats any district as
seat-determining -- the real 6 official Districts (Machozot) this app
still shows are for GEOGRAPHIC DISPLAY of where each bloc's real votes
came from, exactly the same non-seat-determining role Kazakhstan's own
20 divisions play for the Kurultai's own single-nationwide-list vote
(see kazakhstan_client.py's own module docstring for the same real
distinction there).

Real source: English Wikipedia's own "2026 Israeli legislative election"
page -- confirmed live 2026-09-23. Three real, separately-shaped blocks
are parsed here, covering this app's real needs across the whole real
election lifecycle (mirroring russia_duma_client.py's own "one page,
whole lifecycle" convention):
  - Right now (pre-election): the page's own real {{Infobox legislative
      election}} carries partyN/leaderN/current_seatsN/last_electionN for
      every real party that already holds a 25th Knesset seat (plus 3
      more real, newly-registered parties Wikipedia's own editors have
      placed inside an HTML comment purely for infobox-length reasons --
      still real, live data, parsed here exactly the same way; see
      parse_infobox_parties's own docstring). percentageN/seatsN are
      real but empty until counting finishes.
  - After polls close: this SAME page's real {{Election results}}
      template (confirmed present on the equivalent 2022 election page,
      same real shape as kazakhstan_client.py's own) gets added with the
      real full national result -- every real party that ran, not just
      the ~16 the infobox tracks -- see parse_election_results.
  - Also after polls close: this same page's real "===Coalition results
      by district===" wikitable (confirmed present, same real shape, on
      the 2022 election page) -- real per-district vote totals for 4
      real BLOCS (Right-wing / Center-left / Arab parties / Other
      parties), across the real 6 Districts this app draws plus real
      Judea and Samaria and Overseas-ballot rows this app deliberately
      does not draw (Judea and Samaria for the same real "don't depict
      disputed territory as settled" policy already applied to Russia's
      own disputed constituencies; Overseas ballots because it is not a
      real place). This is a real BLOC-level breakdown, not per-party --
      no real per-party-per-district table exists anywhere on this page,
      confirmed live -- so the district choropleth this app draws is
      real but coarser-grained than Kazakhstan's own per-party regional
      breakdown, an honest reflection of what the real source actually
      publishes, never a fabricated finer grain.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ingestion.load_wikipedia_polls import clean_cell, fetch_wikitext, parse_table_rows

PAGE_TITLE = "2026 Israeli legislative election"

ELECTION_DATE = "2026-10-27"


def _extract_template_body(wikitext: str, template_name: str) -> str | None:
    """Same real brace-depth-aware template-body extractor as
    kazakhstan_client.py's own (see that module's own docstring) --
    reimplemented here rather than imported, matching this app's own
    established convention of each per-country client staying self-
    contained (see kazakhstan_client.py's own comment on why)."""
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
    """Same real depth-aware splitter as kazakhstan_client.py's own --
    a top-level "|" splits params, but one nested inside {{...}} or
    [[...]] (e.g. a real [[Religious Zionist Party|RZP]] wikilink inside
    a field's own value) never does."""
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
_KEYED_FIELD_NAME_NO_NUM_RE = re.compile(r"^\s*([a-zA-Z_]+)\s*=\s*(.*)$", re.S)


def _parse_keyed_fields(block: str) -> dict[str, dict[int, str]]:
    """Real numbered fields only (partyN, leaderN, ...) -- a real, non-
    numbered field sharing the same block (e.g. this page's own real
    "title"/"before_election" fields, unrelated to any party) is simply
    never matched here, not an error."""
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
        m = _KEYED_FIELD_NAME_NO_NUM_RE.match(param)
        if not m:
            continue
        out[m.group(1)] = m.group(2).strip()
    return out


def _strip_balanced(text: str, open_marker: str, close_marker: str) -> str:
    """Removes every real, complete open_marker...close_marker span,
    depth aware ONLY on that same exact marker pair -- correct as long
    as open_marker/close_marker can't themselves be nested inside a
    DIFFERENT bracket construct that also ends in close_marker (true for
    <ref>...</ref> and <!--...-->, never real double-nested in practice
    here). See _strip_double_brace_templates for the real {{efn|...}}
    case, which needs GENERIC "{{"/"}}" depth tracking instead, since a
    real nested {{cite web|...}} template's own "}}" would otherwise
    wrongly end an outer {{efn|...}}'s own match early."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i:i + len(open_marker)] == open_marker:
            depth = 1
            j = i + len(open_marker)
            while j < n and depth > 0:
                if text[j:j + len(open_marker)] == open_marker:
                    depth += 1
                    j += len(open_marker)
                    continue
                if text[j:j + len(close_marker)] == close_marker:
                    depth -= 1
                    j += len(close_marker)
                    continue
                j += 1
            i = j
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _strip_double_brace_templates(text: str, template_name_prefix: str) -> str:
    """Removes every real, complete {{<template_name_prefix>...}} span,
    tracking GENERIC "{{"/"}}" depth from the opener onward (not just
    recurrences of template_name_prefix itself) -- confirmed live
    necessary: leader2's own real {{efn|...}} wraps a real nested
    {{cite web|...}}</ref>...}} inside a <ref>...</ref>, and that nested
    template's own "}}" must count toward closing the OUTER {{efn's own
    real depth, never end the match early on its own."""
    out: list[str] = []
    i = 0
    n = len(text)
    opener = "{{" + template_name_prefix
    while i < n:
        if text[i:i + len(opener)] == opener:
            depth = 1
            j = i + len(opener)
            while j < n and depth > 0:
                two = text[j:j + 2]
                if two == "{{":
                    depth += 1
                    j += 2
                    continue
                if two == "}}":
                    depth -= 1
                    j += 2
                    continue
                j += 1
            i = j
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _strip_wikilink(text: str) -> str:
    text = _strip_double_brace_templates(text, "efn")
    # Self-closing <ref .../> stripped BEFORE the real open/close pair
    # scan below -- otherwise _strip_balanced would treat its own "<ref"
    # prefix as an opener with no real "</ref>" closer ever coming for
    # IT specifically, and wrongly consume everything up to some later,
    # unrelated ref's own real closing tag instead.
    text = re.sub(r"<ref[^>]*/>", "", text)
    text = _strip_balanced(text, "<ref", "</ref>")
    text = _strip_balanced(text, "<!--", "-->")
    text = re.sub(r"<wbr\s*/?>", "", text)
    text = re.sub(r"\[\[([^|\]]*\|)?([^\]]+)\]\]", r"\2", text)
    text = re.sub(r"''+", "", text)
    return text.strip()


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


def _parse_pct(text: str) -> float | None:
    text = (text or "").strip().rstrip("%").strip()
    if not text or text in ("–", "-", "—"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _parse_seat_change(text: str) -> int | None:
    # A footnote after the number ("−9{{efn|includes Gideon Saar's New Hope party's 4 seats}}") must not hide the real change.
    text = re.sub(r"\{\{.*?\}\}|<ref[^>]*?/>|<ref[^>]*>.*?</ref>", "", text or "", flags=re.DOTALL).strip()
    if not text or text in ("–", "-", "—") or text.lower() == "new":
        return None
    text = text.replace("–", "-").replace("—", "-").replace("\u2212", "-").replace("+", "")
    try:
        return int(text)
    except ValueError:
        return None


@dataclass(frozen=True)
class InfoboxParty:
    number: int
    name: str
    leader: str | None
    current_seats: int | None  # real outgoing (25th Knesset) seat count
    last_election_seats: int | None  # real 2022 result, for context
    percentage: float | None  # real, populated only once counted
    seats: int | None  # real, populated only once counted


def parse_infobox_parties(wikitext: str) -> list[InfoboxParty]:
    """Real party roster from the page's own real {{Infobox legislative
    election}} -- confirmed live: 16 real parties total, 13 shown live in
    the infobox plus 3 more (Yashar, Amcha Yisrael, Reservists-NEP) real
    Wikipedia editors placed inside a real "<!-- ... -->" HTML comment
    purely to keep the RENDERED infobox short -- this parser reads the
    real wikitext directly (not the rendered page), so that real length
    constraint doesn't apply here; both groups are parsed identically. A
    real 22 more of the real 38 lists submitted to the Central Elections
    Committee (see this module's own docstring) have no real infobox
    entry at all -- genuinely too minor for Wikipedia's own editors to
    have added yet, not something this parser can recover; never
    guessed at here."""
    body = _extract_template_body(wikitext, "Infobox legislative election")
    if not body:
        return []
    fields = _parse_keyed_fields(body)
    party_field = fields.get("party", {})
    out: list[InfoboxParty] = []
    for number in sorted(party_field):
        name = _strip_wikilink(party_field[number])
        if not name:
            continue
        leader_raw = fields.get("leader", {}).get(number)
        out.append(InfoboxParty(
            number=number,
            name=name,
            leader=_strip_wikilink(leader_raw) if leader_raw else None,
            current_seats=_parse_int(fields.get("current_seats", {}).get(number, "")),
            last_election_seats=_parse_int(fields.get("last_election", {}).get(number, "")),
            percentage=_parse_pct(fields.get("percentage", {}).get(number, "")),
            seats=_parse_int(fields.get("seats", {}).get(number, "")),
        ))
    return out


@dataclass(frozen=True)
class PartyResult:
    number: int
    name: str
    votes: int | None
    seats: int
    seat_change: int | None
    color: str | None  # real, only when this page's own template gives one inline


def parse_election_results(wikitext: str) -> list[PartyResult]:
    """Real full national result from the page's own real {{Election
    results}} template -- same real shape as kazakhstan_client.py's own,
    confirmed live against the equivalent (already-decided) 2022 Israeli
    election page. Empty (not an error) until real counting finishes and
    this template is actually added to the 2026 page."""
    body = _extract_template_body(wikitext, "Election results")
    if not body:
        return []
    fields = _parse_keyed_fields(body)
    party_field = fields.get("party", {})
    out: list[PartyResult] = []
    for number in sorted(party_field):
        name = _strip_wikilink(party_field[number])
        if not name:
            continue
        color_raw = fields.get("color", {}).get(number)
        out.append(PartyResult(
            number=number,
            name=name,
            votes=_parse_int(fields.get("votes", {}).get(number, "")),
            seats=_parse_int(fields.get("seats", {}).get(number, "")) or 0,
            seat_change=_parse_seat_change(fields.get("sc", {}).get(number, "")),
            color=("#" + color_raw.lstrip("#")) if color_raw else None,
        ))
    return out


def parse_electorate(wikitext: str) -> int | None:
    body = _extract_template_body(wikitext, "Election results")
    if not body:
        return None
    plain = _parse_plain_fields(body)
    return _parse_int(plain.get("electorate", ""))


def parse_invalid_votes(wikitext: str) -> int | None:
    body = _extract_template_body(wikitext, "Election results")
    if not body:
        return None
    plain = _parse_plain_fields(body)
    return _parse_int(plain.get("invalid", ""))


# Real, confirmed-live (2026-09-23) English display names for the 6 real
# Districts this app draws (see ingestion/build_israel_election_results.py's
# own module docstring for the real Natural Earth source these match) --
# used to filter this page's own real "Coalition results by district"
# table down to just those 6, dropping Judea and Samaria/Overseas ballots
# (see this module's own top docstring for why).
DRAWN_DISTRICT_NAMES = {
    "Central", "Haifa", "Jerusalem", "Northern", "Southern", "Tel Aviv",
}

BLOC_KEYS = ["right_wing", "center_left", "arab_parties", "other"]


@dataclass(frozen=True)
class DistrictBlocResult:
    name: str
    votes_by_bloc: dict[str, int] = field(default_factory=dict)
    total_votes: int | None = None
    leading_bloc: str | None = None


_BY_DISTRICT_SECTION_RE = re.compile(r"===\s*Coalition results by district\s*===(.*?)(?=\n==|\Z)", re.S)


def _clean_cell_bold(raw_text: str) -> tuple[str, bool]:
    """Real bold-cell winner marker (see parse_district_bloc_results's
    own docstring) checked on the RAW wikitext, since clean_cell's own
    real "'''?" strip (see load_wikipedia_polls.clean_cell) already eats
    every real bold marker before this function would ever see it
    otherwise -- confirmed live: checking the cleaned text always missed
    every real winner."""
    is_bold = "'''" in raw_text
    return clean_cell(raw_text), is_bold


def parse_district_bloc_results(wikitext: str) -> list[DistrictBlocResult]:
    """Real per-district bloc vote totals from the page's own real
    "Coalition results by district" wikitable -- see this module's own
    top docstring for the real 4-bloc grain this table actually
    publishes (never a fabricated per-party breakdown) and for why
    Judea and Samaria/Overseas ballots/the final Total row are excluded
    here (matched against DRAWN_DISTRICT_NAMES). Empty (not an error)
    until real counting finishes and this section is actually added to
    the 2026 page -- confirmed live only on the already-decided 2022
    page so far."""
    section_m = _BY_DISTRICT_SECTION_RE.search(wikitext)
    if not section_m:
        return []
    table_m = re.search(r"\{\|(.*?)\n\|\}", section_m.group(1), re.S)
    if not table_m:
        return []
    _header, rows = parse_table_rows("{|" + table_m.group(1) + "\n|}")
    out: list[DistrictBlocResult] = []
    for row in rows:
        cells = [c for c in row]
        if len(cells) < 6:
            continue
        name = _strip_wikilink(clean_cell(cells[0]))
        if name not in DRAWN_DISTRICT_NAMES:
            continue
        votes_by_bloc: dict[str, int] = {}
        leading_bloc: str | None = None
        for i, key in enumerate(BLOC_KEYS):
            text, is_bold = _clean_cell_bold(cells[1 + i])
            votes = _parse_int(text)
            if votes is not None:
                votes_by_bloc[key] = votes
            if is_bold:
                leading_bloc = key
        total_votes = _parse_int(clean_cell(cells[5])) if len(cells) > 5 else None
        out.append(DistrictBlocResult(
            name=name, votes_by_bloc=votes_by_bloc, total_votes=total_votes, leading_bloc=leading_bloc,
        ))
    return out


_PAGE_CACHE: tuple[float, str] | None = None
PAGE_TTL_SECONDS = 600


def fetch() -> str | None:
    """The election page's wikitext, re-read from Wikipedia at most every PAGE_TTL_SECONDS: the results refresh runs every couple of minutes while the count is live (it now reads the CEC export for the
    numbers), and the page only supplies the roster, list symbols and leaders -- polling Wikipedia that often just earns a rate limit shared with every other Wikimedia lookup the program makes."""
    global _PAGE_CACHE
    import time

    now = time.monotonic()
    if _PAGE_CACHE is not None and now - _PAGE_CACHE[0] < PAGE_TTL_SECONDS:
        return _PAGE_CACHE[1]
    text = fetch_wikitext(PAGE_TITLE)
    if text is not None:
        _PAGE_CACHE = (now, text)
    return text if text is not None else (_PAGE_CACHE[1] if _PAGE_CACHE else None)
