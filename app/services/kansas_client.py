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
class _ParsedRace:
    heading: str  # verbatim <h3> text, e.g. "United States Senate (R)"
    precincts_reporting: int
    total_precincts: int
    candidates: list[tuple[str, int, float]]  # (name, votes, pct 0-1)


_PRECINCTS_RE = re.compile(r"Precincts Reporting:\s*(\d+)\s*of\s*(\d+)", re.IGNORECASE)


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
                cols = row.find_all("div", recursive=False)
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
