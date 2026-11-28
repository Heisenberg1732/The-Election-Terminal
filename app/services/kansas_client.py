"""Client for Kansas's official election-night-reporting page
(https://www.kssos.org/ent/kssos_ent.html).

Reverse-engineered against the real, live page during the Aug 4, 2026
primary -- no JSON/XML API exists behind it; it's a single, large,
server-regenerated static HTML file (the page's own `<meta
http-equiv="Refresh" content="300">` implies a ~5-minute update cadence, so
poll no faster than that).

Real, verified structure: each race is one `<div class="race">` block
containing an `<h3>` heading (e.g. "United States Senate (R)", "United
States House of Representatives 1 (D)" -- note the *state* legislature
races are named "Kansas House of Representatives N", so office matching
must require the "united states" prefix or it will conflate the two), a
`.race-subheading` with "Precincts Reporting: X of Y" text, and a
`.race-candidate-list` of `.row` divs, each either a real candidate
(name/votes/pct in `.col-6`/`.col-2`/`.col-1`), a spacer row (skipped, has
no candidate cells), or a trailing "Total Votes" summary row (skipped by
name).

Real per-county breakdown, for the races that have one (confirmed live:
present for Senate/Governor/some others, absent for several down-ballot
races on the same page -- a real page-generation gap, not a parsing bug;
handled by simply returning no county data for that race, same as any
other real availability gap): each race's own `.race-details` block embeds
a clickable Kansas county map (`<map><area .../></map>`, one `<area>` per
one of Kansas's 105 real counties), whose `alt` attribute is that county's
real plain name (e.g. "Allen") and whose `title` attribute embeds a full,
real, county-specific HTML mini-table (unescaped, i.e. literal `<td>` tags
inside the attribute value -- confirmed BeautifulSoup parses this
correctly as a plain string attribute despite that) with that COUNTY's own
"X of Y precincts reporting" line and its own real party-prefixed
candidate/vote rows (e.g. "R-Roger Marshall", "1,191") -- see
_parse_county_tooltip.

Pure functions only -- no ResultsProvider/DB/network dependency here (the
network fetch itself lives in results_provider.py, same separation
clarity_client.py and enhanced_voting_client.py use) -- independently
testable with literal HTML fixtures.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from bs4 import BeautifulSoup

from app.models.election import OfficeType

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}
RESULTS_URL = "https://www.kssos.org/ent/kssos_ent.html"


@dataclass(frozen=True)
class KansasChoiceResult:
    name: str
    votes: int
    vote_pct: float  # from the page's own displayed "%" column
    pct_reporting: float  # precincts reporting / total precincts


@dataclass(frozen=True)
class KansasCountyResult:
    county_name: str  # real Kansas county name, e.g. "Allen" (verified against this app's own County table)
    votes: int
    pct_reporting: float  # this COUNTY's own real precincts-reporting fraction, not the statewide figure


@dataclass(frozen=True)
class _ParsedRace:
    heading: str  # verbatim <h3> text, e.g. "United States Senate (R)"
    precincts_reporting: int
    total_precincts: int
    candidates: list[tuple[str, int, float]]  # (name, votes, pct 0-1)
    # {candidate_name: [KansasCountyResult, ...]} -- empty when this race's
    # page section has no embedded county map at all (a real, disclosed
    # per-race gap -- see module docstring).
    county_results: dict[str, list[KansasCountyResult]]


_PRECINCTS_RE = re.compile(r"Precincts Reporting:\s*(\d+)\s*of\s*(\d+)", re.IGNORECASE)
_COUNTY_PRECINCTS_RE = re.compile(r"(\d+)\s*of\s*(\d+)\s*precincts reporting", re.IGNORECASE)
_PARTY_PREFIX_RE = re.compile(r"^[A-Za-z]{1,3}-")


def _parse_county_tooltip(title_html: str) -> tuple[str, float, list[tuple[str, int]]] | None:
    """One county `<area>`'s real tooltip table -> (county name, that
    county's own real pct_reporting, [(candidate name, votes), ...]).
    Candidate names here carry a real party-prefix Kansas embeds
    (e.g. "R-Roger Marshall") -- stripped here since this app's own
    Candidate rows never include it."""
    inner = BeautifulSoup(title_html, "html.parser")
    county_span = inner.find("span", class_="county")
    if county_span is None:
        return None
    county_name = county_span.get_text(strip=True)
    if county_name.lower().endswith(" county"):
        county_name = county_name[: -len(" county")]

    header_text = inner.get_text(" ", strip=True)
    m = _COUNTY_PRECINCTS_RE.search(header_text)
    pct_reporting = (int(m.group(1)) / int(m.group(2))) if m and int(m.group(2)) else 0.0

    texts = [td.get_text(strip=True) for td in inner.find_all("td")]
    try:
        start = texts.index("Votes") + 1
    except ValueError:
        return county_name, pct_reporting, []

    pairs: list[tuple[str, int]] = []
    rest = texts[start:]
    i = 0
    while i < len(rest) - 1:
        name_text, votes_text = rest[i], rest[i + 1]
        if not name_text or not votes_text.replace(",", "").isdigit():
            i += 1
            continue
        name = _PARTY_PREFIX_RE.sub("", name_text).strip()
        pairs.append((name, int(votes_text.replace(",", ""))))
        i += 2
    return county_name, pct_reporting, pairs


def _parse_county_breakdown(race_div) -> dict[str, list[KansasCountyResult]]:
    """Every real county's own results for one race block, keyed by
    candidate name -- empty dict if this race's section has no embedded
    county map (see module docstring)."""
    county_map = race_div.find("map")
    if county_map is None:
        return {}
    by_candidate: dict[str, list[KansasCountyResult]] = {}
    for area in county_map.find_all("area"):
        title = area.get("title")
        if not title:
            continue
        parsed = _parse_county_tooltip(title)
        if parsed is None:
            continue
        county_name, pct_reporting, pairs = parsed
        for name, votes in pairs:
            by_candidate.setdefault(name, []).append(
                KansasCountyResult(county_name=county_name, votes=votes, pct_reporting=pct_reporting)
            )
    return by_candidate


def parse_page(html: str) -> list[_ParsedRace]:
    """Parse every race block on the statewide results page."""
    soup = BeautifulSoup(html, "html.parser")
    races = []
    for race_div in soup.select("div.race"):
        h3 = race_div.find("h3")
        if h3 is None:
            continue
        heading = h3.get_text(strip=True)

        subheading = race_div.select_one(".race-subheading")
        precincts_reporting, total_precincts = 0, 0
        if subheading is not None:
            m = _PRECINCTS_RE.search(subheading.get_text(" ", strip=True))
            if m:
                precincts_reporting, total_precincts = int(m.group(1)), int(m.group(2))

        candidates = []
        candidate_list = race_div.select_one(".race-candidate-list")
        if candidate_list is not None:
            for row in candidate_list.select(".row"):
                col6 = row.select_one(".col-6 p")
                col2 = row.select_one(".col-2 p")
                col1 = row.select_one(".col-1 p")
                if col6 is None or col2 is None:
                    continue  # spacer row
                name = col6.get_text(strip=True)
                if name == "Total Votes" or not name:
                    continue
                votes_text = col2.get_text(strip=True).replace(",", "")
                if not votes_text.isdigit():
                    continue
                votes = int(votes_text)
                pct_text = (col1.get_text(strip=True) if col1 else "").rstrip("%")
                try:
                    pct = float(pct_text) / 100.0 if pct_text else 0.0
                except ValueError:
                    pct = 0.0
                candidates.append((name, votes, pct))

        races.append(_ParsedRace(
            heading=heading,
            precincts_reporting=precincts_reporting,
            total_precincts=total_precincts,
            candidates=candidates,
            county_results=_parse_county_breakdown(race_div),
        ))
    return races


def _normalize(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s.lower())).strip()


_OFFICE_KEYWORDS: dict[OfficeType, tuple[str, ...]] = {
    OfficeType.GOVERNOR: ("governor",),
    OfficeType.SENATE: ("united states senate",),
    OfficeType.HOUSE: ("united states house of representatives",),
    OfficeType.ATTORNEY_GENERAL: ("attorney general",),
    OfficeType.SECRETARY_OF_STATE: ("secretary of state",),
}

_AT_LARGE_DISTRICT_VALUES = {None, "", "0", "00"}
_PARTY_SUFFIX = {"DEM": "(d)", "REP": "(r)"}


def match_race(races: list[_ParsedRace], office_type: OfficeType, party: str | None, district: str | None) -> _ParsedRace | None:
    """Best-effort match of an Office/party to one parsed race block.

    Returns None (never a guess) when there's no keyword match, the party
    suffix doesn't disambiguate a party primary, or a House district
    number remains ambiguous.
    """
    keywords = _OFFICE_KEYWORDS.get(office_type)
    if not keywords:
        return None

    matches = [r for r in races if any(kw in _normalize(r.heading) for kw in keywords)]
    if not matches:
        return None

    if party:
        suffix = _PARTY_SUFFIX.get(party.upper())
        if suffix:
            matches = [r for r in matches if r.heading.strip().lower().endswith(suffix)]

    if office_type == OfficeType.HOUSE and district not in _AT_LARGE_DISTRICT_VALUES:
        d = (district or "").lstrip("0") or "0"
        matches = [r for r in matches if re.search(rf"\b{re.escape(d)}\b", _normalize(r.heading))]

    if len(matches) == 1:
        return matches[0]
    return None


def race_to_results(race: _ParsedRace) -> list[KansasChoiceResult]:
    pct_reporting = (race.precincts_reporting / race.total_precincts) if race.total_precincts else 0.0
    return [
        KansasChoiceResult(name=name, votes=votes, vote_pct=pct, pct_reporting=pct_reporting)
        for name, votes, pct in race.candidates
    ]


def race_to_county_results(race: _ParsedRace) -> dict[str, list[KansasCountyResult]]:
    """{candidate name: [KansasCountyResult, ...]} -- real per-county rows
    for this race, or an empty dict for a race whose page section has no
    embedded county map (see module docstring)."""
    return race.county_results
