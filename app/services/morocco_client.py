"""Client for the 2026 Moroccan general election (House of Representatives,
all 395 seats, 23 September 2026).

Real source: English Wikipedia's own "2026 Moroccan general election"
page -- confirmed live 2026-09-15, structured around the same real
{{Infobox legislative election}} + {{Election results}} template
convention this app's own US-state scrapers already parse (see
ingestion/load_wikipedia_polls.py's own shared fetch_wikitext, reused
here directly since this page -- unlike Russia's own results page --
lives on EN Wikipedia, not a different-language wiki, so no separate
retry/session plumbing is needed here).

Real, sourced complications this module handles, confirmed live, not
assumed:
  - The page's own real {{Election results}} template lists all 28 real
    parties (party1..party28) actually contesting -- every one of them
    with real, currently-BLANK votes/seats placeholders pending the real
    23 September 2026 vote. This module returns every real party with
    None in place of a still-unknown real number; a later re-scrape (see
    app/services/morocco_updater.py) picks up real numbers once
    Wikipedia's own editors fill them in after polls close.
  - The page's own real {{Infobox legislative election}} block only ever
    carries the top 11 real parties (the ones with real 2021 seats) --
    each with its own real current leader. The other 17 real parties
    appear ONLY in the results template, with no real leader name
    available from this page at all -- left None here, never guessed at.
  - The infobox and results-template blocks' own real party NUMBERING
    disagrees for several real parties (e.g. Constitutional Union is
    real party7 in the infobox but real party6 in the results template)
    -- matched here by real wikilink target instead (see
    _wikilink_target's own docstring).
  - The infobox's own real "last_electionN" fields are NOT used here --
    confirmed live: real party1 (RNI) and real party4 (USFP)'s own real
    values are transposed on the live page (last_election1=34,
    last_election4=102, the reverse of each party's own real, correct
    2021 result), a real Wikipedia editing error on this one field
    specifically (current_seatsN, and every other real field, check out
    correctly). This app's own real, independently-verified 2021 result
    per party -- sourced directly from the dedicated "2021 Moroccan
    general election" page's own real results table, not this field --
    lives instead in ingestion/build_morocco_election_results.py's own
    PARTY_2021_RESULTS.
  - The real electoral system has two real tiers per party: real
    "regional list" votes/seats (90 seats, 12 regional constituencies,
    women-only lists) and real "local list" votes/seats (305 seats, 92
    local constituencies) -- confirmed live via the template's own real
    "|firstround=Regional lists |secondround=Local lists" labels, kept
    as separate real fields here (regional_votes/seats vs. local_votes/
    seats) rather than only a combined total.

Real sub-national (region-level) GEOGRAPHIC breakdown, found 2026-10-07:
a separate real English Wikipedia page, "Results breakdown of the 2026
Moroccan general election" (linked from the main page's own real
"==Results==" section via {{Further|...}}), carries one real
{{Election results}} template per real Moroccan region (the same real
template shape parse_results above already parses, just once per real
region instead of once nationally), each listing that region's own real
per-party regional-list/local-list votes and seats, nested under further
real "===constituency===" subsections, one per local-list constituency
(92 in all, 305 seats -- confirmed 2026-10-11, cited to Hespress); see
parse_constituency_results below. Boundaries for those constituencies
are not published, so the map draws them on province/prefecture
polygons (see ingestion/morocco_constituencies.py). See also
parse_region_results below. The real Ministry of
Interior elections portal (elections.ma/elections/legislatives/
resultats.aspx) remains unreachable from this app's own network
(Cloudflare 403, confirmed live 2026-09-28) -- this Wikipedia breakdown
page is used instead, same real-secondary-source convention as every
other country in this app whose own primary EMB site is unreachable.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


PAGE_TITLE = "2026 Moroccan general election"
REGION_BREAKDOWN_PAGE_TITLE = "Results breakdown of the 2026 Moroccan general election"

# Real Wikipedia section heading (that page's own real spelling) -> this
# app's own real region id (geo/morocco_regions.geojson's own `id`
# property) -- explicit, not fuzzy-matched, since two real regions'
# own real transliterations genuinely differ between the two sources
# (Wikipedia's own heading "Marrakech-Safi" vs. this app's own
# "Marrakesh-Safi", both real spellings of the same real region) and a
# fuzzy match risks silently pairing the wrong two names elsewhere.
REGION_HEADING_TO_ID: dict[str, str] = {
    "Tangier-Tétouan-Al Hoceima": "tangier_tetouan_al_hoceima",
    "Oriental": "oriental",
    "Fès-Meknès": "fes_meknes",
    "Rabat-Salé-Kénitra": "rabat_sale_kenitra",
    "Béni Mellal-Khénifra": "beni_mellal_khenifra",
    "Casablanca-Settat": "casablanca_settat",
    "Marrakech-Safi": "marrakesh_safi",
    "Drâa-Tafilalet": "draa_tafilalet",
    "Souss-Massa": "souss_massa",
    "Guelmim-Oued Noun": "guelmim_oued_noun",
    "Laâyoune-Sakia El Hamra": "laayoune_sakia_el_hamra",
    "Dakhla-Oued Ed-Dahab": "dakhla_oued_ed_dahab",
}


def _wikilink_target(text: str) -> str:
    """The real article title a [[Target|Display]] or bare [[Target]]
    wikilink points to -- NEVER its own display text, which can differ
    between the infobox and the results template for the exact same
    real party. Confirmed live: this page's own real party numbering
    genuinely is NOT consistent between those two blocks for several
    real parties (e.g. Constitutional Union is real party7 in the
    infobox but real party6 in the results template) -- matching the
    two blocks up by raw index alone silently attaches one real party's
    own real leader/2021-seat-count to a DIFFERENT real party's name.
    Wikilink target is the one real, stable key both blocks agree on.
    A real {{ill|Name|fr|...}} interlanguage-link target, or plain
    (non-wikilinked) text -- e.g. a real leader given as bare "Mohamed
    Joudar" -- returns itself/its own real name unchanged."""
    text = text.strip()
    m = re.match(r"^\{\{ill\|([^|}]+)\|", text)
    if m:
        return m.group(1).strip()
    m = re.match(r"^\[\[([^|\]]+)", text)
    if m:
        return m.group(1).strip()
    return text


def _strip_wikilink(text: str) -> str:
    # {{ill|Name|fr|...}} -- a real "interlanguage link" template used for
    # a real party with no English article yet (e.g. the Moroccan Greens
    # Party) -- resolves to just its own real display name.
    text = re.sub(r"\{\{ill\|([^|}]+)\|[^}]*\}\}", r"\1", text)
    text = re.sub(r"\[\[([^|\]]*\|)?([^\]]+)\]\]", r"\2", text)
    text = re.sub(r"''+", "", text)  # ''Collective leadership''-style italics markup
    return text.strip()


def _parse_int(text: str) -> int | None:
    text = text.strip()
    if not text or text in ("–", "-", "—"):
        return None
    m = re.search(r"-?[\d,]+", text)
    if not m:
        return None
    try:
        return int(m.group(0).replace(",", ""))
    except ValueError:
        return None


@dataclass(frozen=True)
class PartyResult:
    number: int  # the page's own real party index (1-28) in the RESULTS template specifically
    name: str
    leader: str | None  # None for a real collective-leadership party, or a party absent from the infobox
    regional_votes: int | None
    regional_seats: int | None
    local_votes: int | None
    local_seats: int | None
    total_seats: int | None
    seat_change: int | None


def _split_template_params(text: str) -> list[str]:
    """Splits a real {{Template|key1=val1|key2=val2|...}} invocation's
    own body into one real string per "|"-separated param -- but only on
    a "|" that isn't itself inside a real nested {{...}} template (e.g.
    "colour16={{party colour|Equity Party (Morocco)}}") or a real
    [[wikilink|display text]]'s own internal "|". A naive split on every
    "|" would wrongly cut a real param's own value apart at either of
    those (confirmed live: this real page's own real results template
    has both cases), the same real class of bug already fixed once this
    app's own load_wikipedia_polls.py side (see that module's own
    _split_outside_braces)."""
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


_KEYED_FIELD_NAME_RE = re.compile(r"^\s*(\w+?)(\d+)(_2)?\s*=\s*(.*)$", re.S)


def _parse_keyed_fields(block: str) -> dict[str, dict[int, str]]:
    """Real {{Template|key1=val|key1_2=val|key2=val|...}} params of the
    shape "keyN[_2] = value" (any real key, any real trailing digit
    index, an optional real "_2" second-tier suffix) -- e.g. real
    "leader3 = [[Nizar Baraka]]" -> fields["leader"][3] = "[[Nizar
    Baraka]]", real "votes1_2 = " -> fields["votes_2"][1] = "". Shared by
    both real blocks this module parses (the infobox and the results
    template), which use the exact same real "key[_2]+index" convention.
    """
    fields: dict[str, dict[int, str]] = {}
    for param in _split_template_params(block):
        m = _KEYED_FIELD_NAME_RE.match(param)
        if not m:
            continue
        key_base, idx, suffix, value = m.group(1), int(m.group(2)), m.group(3) or "", m.group(4).strip()
        key = key_base + suffix
        fields.setdefault(key, {})[idx] = value
    return fields


_ELECTORATE_RE = re.compile(r"\|electorate=(\d+)")


def parse_electorate(wikitext: str) -> int | None:
    m = _ELECTORATE_RE.search(wikitext)
    return int(m.group(1)) if m else None


def parse_results(wikitext: str) -> list[PartyResult]:
    """All 28 real parties from the page's own real {{Election results}}
    template (party1..party28), each merged with that same real party's
    own real current leader + real 2021 baseline seat count from the
    page's own real {{Infobox legislative election}} block where present
    -- matched by real wikilink TARGET, never by raw index (see
    _wikilink_target's own docstring for why: the two blocks' own real
    party numbering genuinely disagrees for several real parties)."""
    infobox_m = re.search(r"\{\{Infobox legislative election(.*?)\n\}\}", wikitext, re.S)
    infobox_fields = _parse_keyed_fields(infobox_m.group(1)) if infobox_m else {}
    infobox_idx_by_target = {
        _wikilink_target(raw): idx for idx, raw in infobox_fields.get("party", {}).items()
    }

    results_m = re.search(r"\{\{Election results(.*?)\n\}\}", wikitext, re.S)
    if not results_m:
        return []
    results_fields = _parse_keyed_fields(results_m.group(1))

    party_names = results_fields.get("party", {})
    out: list[PartyResult] = []
    for number in sorted(party_names):
        raw_name = party_names[number]
        name = _strip_wikilink(raw_name)
        infobox_idx = infobox_idx_by_target.get(_wikilink_target(raw_name))
        leader = None
        if infobox_idx is not None:
            leader_raw = infobox_fields.get("leader", {}).get(infobox_idx)
            leader = _strip_wikilink(leader_raw) if leader_raw else None
        out.append(PartyResult(
            number=number,
            name=name,
            leader=leader,
            regional_votes=_parse_int(results_fields.get("votes", {}).get(number, "")),
            regional_seats=_parse_int(results_fields.get("seats", {}).get(number, "")),
            local_votes=_parse_int(results_fields.get("votes_2", {}).get(number, "")),
            local_seats=_parse_int(results_fields.get("seats_2", {}).get(number, "")),
            total_seats=_parse_int(results_fields.get("totseats", {}).get(number, "")),
            seat_change=_parse_int(results_fields.get("sc", {}).get(number, "")),
        ))
    return out


@dataclass(frozen=True)
class RegionPartyResult:
    """One real party's own real result within one real Moroccan region --
    same real regional-list/local-list tier split as PartyResult above,
    just scoped to a single real region's own real
    {{Election results}} template on REGION_BREAKDOWN_PAGE_TITLE rather
    than the national page's own one national template."""

    name: str
    regional_votes: int | None
    regional_seats: int | None
    local_votes: int | None
    local_seats: int | None
    total_seats: int | None


_LEVEL2_HEADING_RE = re.compile(r"^==([^=\n][^\n]*?)==\s*$", re.MULTILINE)


def _clean_region_heading(raw: str) -> str:
    # Real headings carry a real trailing {{efn|name=EH}} footnote marker
    # on 3 of the 12 real regions (the real Western Sahara-adjacent ones
    # whose own status that footnote disputes) -- stripped here since it's
    # not part of the real region's own name.
    return re.sub(r"\{\{efn[^}]*\}\}", "", raw).strip()


def parse_region_results(wikitext: str) -> dict[str, list[RegionPartyResult]]:
    """Every real Moroccan region's own real per-party result, from
    REGION_BREAKDOWN_PAGE_TITLE's own real level-2 ("==Region==") section
    headings, each followed by that region's own real
    {{Election results}} template -- see module docstring. Keyed by this
    app's own real region id (REGION_HEADING_TO_ID), not the raw heading
    text. A heading this module doesn't recognize (REGION_HEADING_TO_ID
    has no entry for it -- e.g. a real "==Notes==" or "==References=="
    trailer section) is skipped rather than guessed at."""
    headings = list(_LEVEL2_HEADING_RE.finditer(wikitext))
    out: dict[str, list[RegionPartyResult]] = {}
    for i, m in enumerate(headings):
        region_name = _clean_region_heading(m.group(1))
        region_id = REGION_HEADING_TO_ID.get(region_name)
        if region_id is None:
            continue
        section_start = m.end()
        section_end = headings[i + 1].start() if i + 1 < len(headings) else len(wikitext)
        section_text = wikitext[section_start:section_end]

        results_m = re.search(r"\{\{Election results(.*?)\n\}\}", section_text, re.S)
        if not results_m:
            continue
        fields = _parse_keyed_fields(results_m.group(1))
        party_names = fields.get("party", {})
        region_results = []
        for number in sorted(party_names):
            name = _strip_wikilink(party_names[number])
            region_results.append(RegionPartyResult(
                name=name,
                regional_votes=_parse_int(fields.get("votes", {}).get(number, "")),
                regional_seats=_parse_int(fields.get("seats", {}).get(number, "")),
                local_votes=_parse_int(fields.get("votes_2", {}).get(number, "")),
                local_seats=_parse_int(fields.get("seats_2", {}).get(number, "")),
                total_seats=_parse_int(fields.get("totseats", {}).get(number, "")),
            ))
        out[region_id] = region_results
    return out


@dataclass(frozen=True)
class ConstituencyPartyResult:
    name: str
    votes: int | None
    seats: int | None


@dataclass(frozen=True)
class ConstituencyResult:
    """One of the 92 local-list constituencies (305 of the 395 seats).
    `seats` per party are local-list seats only; the 90 regional-list
    seats are decided per region, not per constituency."""

    name: str
    region_id: str
    parties: list[ConstituencyPartyResult]
    turnout_pct: float | None
    electorate: int | None


_LEVEL3_HEADING_RE = re.compile(r"^===([^=\n][^\n]*?)===\s*$", re.MULTILINE)
_TURNOUT_RE = re.compile(r"\|\s*turnout\s*=\s*([\d.]+)")
_ELECTORATE_FIELD_RE = re.compile(r"\|\s*electorate\s*=\s*([\d,]+)")


def parse_constituency_results(wikitext: str) -> dict[str, list[ConstituencyResult]]:
    """Every local-list constituency's own result, from the level-3
    ("===Constituency===") sections nested under each region's level-2
    heading on REGION_BREAKDOWN_PAGE_TITLE. Keyed by this app's region id
    (REGION_HEADING_TO_ID). Each constituency has its own
    {{Election results}} template (votes + seats per party, plus a
    turnout figure and a source note); a constituency section without one
    is skipped, never filled in."""
    level2 = list(_LEVEL2_HEADING_RE.finditer(wikitext))
    out: dict[str, list[ConstituencyResult]] = {}
    for i, m in enumerate(level2):
        region_id = REGION_HEADING_TO_ID.get(_clean_region_heading(m.group(1)))
        if region_id is None:
            continue
        section_end = level2[i + 1].start() if i + 1 < len(level2) else len(wikitext)
        section = wikitext[m.end():section_end]
        level3 = list(_LEVEL3_HEADING_RE.finditer(section))
        results: list[ConstituencyResult] = []
        for j, h in enumerate(level3):
            name = _strip_wikilink(h.group(1)).strip()
            body_end = level3[j + 1].start() if j + 1 < len(level3) else len(section)
            body = section[h.end():body_end]
            template = re.search(r"\{\{Election results(.*?)\n\}\}", body, re.S)
            if not template:
                continue
            fields = _parse_keyed_fields(template.group(1))
            party_names = fields.get("party", {})
            parties = [
                ConstituencyPartyResult(
                    name=_strip_wikilink(party_names[n]),
                    votes=_parse_int(fields.get("votes", {}).get(n, "")),
                    seats=_parse_int(fields.get("seats", {}).get(n, "")),
                )
                for n in sorted(party_names)
            ]
            turnout_m = _TURNOUT_RE.search(template.group(1))
            electorate_m = _ELECTORATE_FIELD_RE.search(template.group(1))
            results.append(ConstituencyResult(
                name=name,
                region_id=region_id,
                parties=parties,
                turnout_pct=float(turnout_m.group(1)) if turnout_m else None,
                electorate=int(electorate_m.group(1).replace(",", "")) if electorate_m else None,
            ))
        out[region_id] = results
    return out
