"""Client for the 2026 Algerian parliamentary election (People's National
Assembly, all 407 seats, held 2 July 2026 -- already complete/certified,
unlike Morocco's own still-upcoming 2026 election).

Real source: English Wikipedia's own "2026 Algerian parliamentary
election" page -- confirmed live 2026-09-15, structured around the same
real {{Infobox legislative election}} + {{Election results}} template
convention this app's own Morocco/US-state scrapers already parse (see
ingestion/load_wikipedia_polls.py's own shared fetch_wikitext, reused
here directly since this page lives on EN Wikipedia).

Real, sourced structure, confirmed live, not assumed:
  - Unlike Morocco's own results page, this page's real infobox and real
    {{Election results}} template use the SAME real party numbering
    (party1..party23 in both blocks refer to the same real party in each
    case) -- confirmed directly against the live wikitext before writing
    this module, so fields are merged here by plain numeric index, not
    Morocco's own wikilink-target matching (that extra defense exists
    there specifically because a real mismatch was found on that page;
    no such mismatch exists here).
  - The results template carries one extra real row, party24 = "Other
    parties and independent lists" (0 real seats, a real aggregate
    bucket for every remaining real minor list, not a real distinct
    party) -- excluded here by name, never treated as a real 23rd/24th
    party of its own.
  - party23 in both blocks is the real "won at least one seat as an
    independent" bucket -- real party_leader23 is a literal "–" (no
    real single leader), left as None here rather than a fabricated
    placeholder name, same real convention as Denmark's/Faroe's own
    "Independents" rows elsewhere in this app.
  - The page's "By constituency" table also carries one real row group per
    diaspora electoral zone (constituencies 71-78, "First".."Eight
    Diaspora Region"): electorate, turnout, valid votes, and the elected
    deputies (party + name). The vote count per list is NOT published
    there -- only the winners -- so the diaspora zones show winners, never
    a list-by-list vote share. See parse_diaspora_constituencies.
  - The results template's own real "scN" (seat change vs. 2021) field
    uses a real Unicode en dash "–" as its minus sign (e.g. "–7"), and
    the literal text "New" for a real party with no 2021 baseline to
    compare against -- both normalized to this module's own real
    seat_change convention (a real signed int, or None for "no real
    comparable prior number" -- covers both "New" and the real, blank
    "–" used for party24, which this module excludes anyway).
"""
from __future__ import annotations

import re
from dataclasses import dataclass


PAGE_TITLE = "2026 Algerian parliamentary election"

_OTHER_PARTIES_BUCKET_NAME = "Other parties and independent lists"


def _strip_wikilink(text: str) -> str:
    text = re.sub(r"\{\{ill\|([^|}]+)\|[^}]*\}\}", r"\1", text)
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


def _parse_seat_change(text: str) -> int | None:
    """A real signed seat count vs. 2021 (real Unicode en/em dash minus
    signs normalized to a plain "-" first), or None for a real "New"
    party (no real 2021 baseline to compare against) or a real blank/
    unspecified "–" -- the same real "null means no real prior number"
    convention Denmark's/Faroe's own seatChange fields already use in
    this app's own frontend (see swedenPartyNationalRowHtml-adjacent
    "New party in 2026" branches in map_app.js)."""
    text = (text or "").strip()
    if not text or text in ("–", "-", "—"):
        return None
    if text.lower() == "new":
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
    pct: float | None
    last_election_seats: int | None


@dataclass(frozen=True)
class ElectionSummary:
    electorate: int | None
    valid_votes: int | None
    invalid_votes: int | None
    turnout_pct: float | None


def _split_template_params(text: str) -> list[str]:
    """Same real "don't split inside a nested {{...}}/[[...]]" param
    splitter as morocco_client.py's own _split_template_params (see that
    module's own docstring) -- this page's own real results template has
    the same real nested-template case (colour23={{party colour|...}})."""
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


def _extract_template_body(wikitext: str, template_name: str) -> str | None:
    """The full real body of a real "{{TemplateName ... }}" invocation --
    everything between its own opening "{{TemplateName" and the matching
    "}}" that actually closes THAT template, tracking real "{{"/"}}"
    nesting depth rather than a naive non-greedy regex up to the FIRST
    "\\n}}" found. Confirmed live this page's own real {{Election
    results}} template genuinely nests a real {{Legislature diagram
    ...}} sub-template as its own "image=" param (a real seat-diagram
    generator), which itself closes with its own real "\\n}}" well
    before the outer template's own real party1=.../source= params even
    start -- a naive non-greedy match stops there and never sees any
    real party data at all (confirmed: silently returned zero real
    parties before this was found and fixed)."""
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
    # Exclude the final real "}}" that closed this template.
    return wikitext[start_m.end():i - 2]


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


def parse_results(wikitext: str) -> list[PartyResult]:
    """Every real party that contested (party1..N in the results
    template), each merged by plain numeric index with that same real
    party's own real current leader + real 2021 baseline seats/pct from
    the infobox (see this module's own docstring for why plain-index
    matching is safe here, unlike Morocco's page). Excludes the real
    party24 "Other parties and independent lists" bucket -- a real
    aggregate of every remaining real minor list, not a real distinct
    party of its own."""
    infobox_body = _extract_template_body(wikitext, "Infobox legislative election")
    infobox_fields = _parse_keyed_fields(infobox_body) if infobox_body else {}

    results_body = _extract_template_body(wikitext, "Election results")
    if not results_body:
        return []
    results_fields = _parse_keyed_fields(results_body)

    party_names = results_fields.get("party", {})
    out: list[PartyResult] = []
    for number in sorted(party_names):
        raw_name = party_names[number]
        name = _strip_wikilink(raw_name)
        if name == _OTHER_PARTIES_BUCKET_NAME:
            continue
        leader_raw = infobox_fields.get("party_leader", {}).get(number)
        leader = _strip_wikilink(leader_raw) if leader_raw and leader_raw.strip() not in ("–", "-", "—") else None
        pct_raw = infobox_fields.get("percentage", {}).get(number)
        pct = float(pct_raw) if pct_raw else None
        last_election_raw = infobox_fields.get("last_election", {}).get(number)
        last_election_seats = _parse_int(last_election_raw) if last_election_raw and last_election_raw.strip().lower() != "new" else None
        out.append(PartyResult(
            number=number,
            name=name,
            leader=leader,
            votes=_parse_int(results_fields.get("votes", {}).get(number, "")),
            seats=_parse_int(results_fields.get("seats", {}).get(number, "")) or 0,
            seat_change=_parse_seat_change(results_fields.get("sc", {}).get(number, "")),
            pct=pct,
            last_election_seats=last_election_seats,
        ))
    return out


_ELECTORATE_RE = re.compile(r"\|electorate=(\d+)")
_VALID_RE = re.compile(r"\|valid=(\d+)")
_INVALID_RE = re.compile(r"\|invalid=(\d+)")
_TURNOUT_RE = re.compile(r"\|\s*turnout\s*=\s*([\d.]+)%")


def parse_summary(wikitext: str) -> ElectionSummary:
    electorate_m = _ELECTORATE_RE.search(wikitext)
    valid_m = _VALID_RE.search(wikitext)
    invalid_m = _INVALID_RE.search(wikitext)
    turnout_m = _TURNOUT_RE.search(wikitext)
    return ElectionSummary(
        electorate=int(electorate_m.group(1)) if electorate_m else None,
        valid_votes=int(valid_m.group(1)) if valid_m else None,
        invalid_votes=int(invalid_m.group(1)) if invalid_m else None,
        turnout_pct=float(turnout_m.group(1)) if turnout_m else None,
    )


@dataclass(frozen=True)
class DiasporaDeputy:
    party_abbrev: str  # the table's own party label, e.g. "FLN", "IND"
    name: str
    list_name: str | None  # for an independent list, the list's own name


@dataclass(frozen=True)
class DiasporaConstituency:
    number: int  # 71-78 on the source's own constituency numbering
    source_name: str  # e.g. "First Diaspora Region"
    electorate: int | None
    turnout_pct: float | None
    votes_cast: int | None
    valid_pct: float | None
    valid_votes: int | None
    deputies: list[DiasporaDeputy]


def _last_cell_text(line: str) -> str:
    """Text after the last "|" that isn't inside a {{...}}/[[...]] -- the
    cell's own value once any "align=left rowspan=2 |"-style attribute
    prefix is dropped."""
    depth = 0
    last = -1
    i = 0
    while i < len(line):
        two = line[i:i + 2]
        if two in ("{{", "[["):
            depth += 1
            i += 2
            continue
        if two in ("}}", "]]"):
            depth = max(0, depth - 1)
            i += 2
            continue
        if line[i] == "|" and depth == 0:
            last = i
        i += 1
    return line[last + 1:].strip()


_ABBR_RE = re.compile(r"\{\{abbr\|([^|}]+)\|([^}]*)\}\}")


def _parse_pct(text: str) -> float | None:
    m = re.search(r"([\d.]+)\s*%", text or "")
    return float(m.group(1)) if m else None


def parse_constituencies(wikitext: str) -> list[DiasporaConstituency]:
    """Every constituency in the "By constituency" table: the 69 wilaya
    constituencies (numbers 1-69) and the 8 diaspora zones (71-78). A zone's first row carries its name + totals
    (cells with rowspan), followed by one row per elected deputy; rows
    after the first for the same zone only repeat the 3 deputy cells.
    Returns [] if the table is absent -- never partial guesses."""
    start = wikitext.find("====By constituency====")
    if start == -1:
        return []
    end = wikitext.find("\n|}", start)
    if end == -1:
        return []
    out: list[DiasporaConstituency] = []
    current: dict | None = None

    def flush():
        nonlocal current
        if current is not None:
            out.append(DiasporaConstituency(
                number=current["number"], source_name=current["name"],
                electorate=current["electorate"], turnout_pct=current["turnout_pct"],
                votes_cast=current["votes_cast"], valid_pct=current["valid_pct"],
                valid_votes=current["valid_votes"], deputies=current["deputies"],
            ))
        current = None

    last_party: tuple[str, str | None] | None = None

    def parse_party(party_raw: str) -> tuple[str, str | None]:
        list_name = None
        m = _ABBR_RE.search(party_raw)
        if m:
            abbrev = m.group(1).strip()
            lm = re.search(r'"([^"]+)"', m.group(2))
            list_name = lm.group(1) if lm else None
        else:
            abbrev = _strip_wikilink(party_raw)
        return abbrev, list_name

    def add_deputy(party: tuple[str, str | None] | None, name: str) -> None:
        if current is not None and party and party[0] and name:
            current["deputies"].append(DiasporaDeputy(party[0], _strip_wikilink(name), party[1]))

    for row in wikitext[start:end].split("\n|-")[1:]:
        lines = [ln for ln in row.strip().splitlines() if ln.startswith("|")]
        if not lines:
            continue
        cells = [_last_cell_text(ln) for ln in lines]
        m = re.match(r"^(\d+)\s*-\s*(.+)$", cells[0])
        if m:
            flush()
            if len(cells) < 9:
                continue
            current = {
                "number": int(m.group(1)), "name": m.group(2).strip(),
                "electorate": _parse_int(cells[1]), "turnout_pct": _parse_pct(cells[2]),
                "votes_cast": _parse_int(cells[3]), "valid_pct": _parse_pct(cells[4]),
                "valid_votes": _parse_int(cells[5]), "deputies": [],
            }
            last_party = parse_party(cells[7])
            add_deputy(last_party, cells[8])
        elif current is not None:
            # A row opening a new party group has [colour swatch, party, name];
            # the rest of that party's seats are name-only rows.
            if len(cells) >= 3:
                last_party = parse_party(cells[-2])
                add_deputy(last_party, cells[-1])
            elif len(cells) == 1:
                add_deputy(last_party, cells[0])
    flush()
    return out


def parse_diaspora_constituencies(wikitext: str) -> list[DiasporaConstituency]:
    """Just the 8 diaspora zones (constituency numbers 71-78)."""
    return [c for c in parse_constituencies(wikitext) if c.number >= 71]
