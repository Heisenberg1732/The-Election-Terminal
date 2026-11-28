"""Client for California's official 2026 CD-14 special election results
page (electionresults.sos.ca.gov/special/us-rep/district/14) -- the
special-election runoff general between Aisha Wahab and Melissa Hernandez,
2026-08-18.

Reverse-engineered against the live page (no JSON/XML API exists behind
it): server-rendered HTML with a `table.stateCountyCandResultsTbl`
candidate/votes/percent table and a "(N of M) precincts ... reporting"
status line just above it. This app currently only tracks this one CA
special-election race, so unlike the multi-race Kansas/Connecticut clients
this hardcodes a single URL rather than generalizing to every California
special election that might be in progress.

Pure functions only -- no ResultsProvider/DB/network dependency here, same
separation as every other *_client.py in this app. See
app/services/results_provider.py's CaliforniaResultsProvider for the
adapter.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from bs4 import BeautifulSoup

RESULTS_URL = "https://electionresults.sos.ca.gov/special/us-rep/district/14"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}

_PRECINCTS_RE = re.compile(r"\(\s*(\d+)\s*of\s*(\d+)\s*\)\s*precincts", re.IGNORECASE)

# The page's own "County Results" section states this in plain English
# rather than exposing a real per-county breakdown table (verified live,
# CD-14, 2026-08-18: "This district is entirely contained in Alameda
# county."). When a district IS single-county, that county's real
# district-wide total IS the real county-wide total, so this is a real,
# sourced fact to attribute results to -- not a guess. Only matches this
# specific "entirely contained in X county" phrasing; a multi-county
# district's real page instead lists several counties with their own
# separate links, which this deliberately does NOT match (see
# parse_single_county's docstring) rather than guessing which one a voter
# actually lives in.
_SINGLE_COUNTY_RE = re.compile(r"entirely contained in\s+([A-Za-z .'-]+?)\s+county\b", re.IGNORECASE)


@dataclass(frozen=True)
class CaliforniaChoiceResult:
    name: str
    votes: int
    pct_reporting: float  # 0-1 fraction of precincts (partially) reporting


def parse_results(html: str) -> list[CaliforniaChoiceResult] | None:
    soup = BeautifulSoup(html, "html.parser")
    table = soup.select_one("table.stateCountyCandResultsTbl")
    if table is None:
        return None

    precincts_reporting, total_precincts = 0, 0
    m = _PRECINCTS_RE.search(soup.get_text(" ", strip=True))
    if m:
        precincts_reporting, total_precincts = int(m.group(1)), int(m.group(2))
    pct_reporting = (precincts_reporting / total_precincts) if total_precincts else 0.0

    results = []
    body = table.find("tbody") or table
    for row in body.find_all("tr"):
        name_cell = row.select_one("td.candName")
        votes_cell = row.select_one("td.textRight")
        if name_cell is None or votes_cell is None:
            continue
        # candName holds "Name<br/><div class=partyPref>...</div>" -- the
        # candidate's name is the cell's first text node, not the whole
        # cell text (which would also pull in the party-preference div).
        name = name_cell.contents[0].strip() if name_cell.contents else ""
        if not name:
            continue
        votes_text = votes_cell.get_text(strip=True).replace(",", "")
        votes = int(votes_text) if votes_text.isdigit() else 0
        results.append(CaliforniaChoiceResult(name=name, votes=votes, pct_reporting=pct_reporting))
    return results if results else None


def parse_single_county(html: str) -> str | None:
    """The real county name a single-county district's results belong to
    (e.g. "Alameda"), parsed from the page's own "entirely contained in ...
    county" sentence -- None for a multi-county district (or if the page's
    wording ever changes), never guessed. See _SINGLE_COUNTY_RE."""
    m = _SINGLE_COUNTY_RE.search(html)
    return m.group(1).strip() if m else None


# ---------- real, live outstanding-ballot count (same "Alaska model" fix
# applied here: replaces a bare precinct-reporting ratio, which doesn't
# capture California's real Vote-By-Mail count-extension window) ----------
#
# California Elections Code 3020 lets a VBM ballot postmarked on or before
# Election Day arrive and count up to 7 days later (E+7) -- a real,
# substantial gap between "precincts reporting" and true completion,
# confirmed live 2026-08-21: the CA SOS's own June 2026 primary press
# release reported 3.6 MILLION real ballots still outstanding statewide
# days after election night. electionresults.sos.ca.gov -- the same
# stable domain root that always auto-redirects to whichever CA statewide/
# special election is currently live, confirmed live 2026-08-21 currently
# serving "August 18, 2026, California Special Election Results" --
# publishes a real, live, plain-HTML "Unprocessed Ballots Status" page
# with one row per real county, including a genuine "Estimated Total
# Ballots Remaining" figure straight from the state, no computation
# needed. Real, disclosed caveat: the exact hostname has been observed to
# vary by cycle (a prior primary used "dp.electionresults.sos.ca.gov"),
# so this always fetches the bare domain root rather than a hardcoded
# dated subpath, trusting it to keep resolving to whatever's current (as
# confirmed live for the current cycle) rather than assuming that holds
# forever.
UNPROCESSED_BALLOTS_URL = "https://electionresults.sos.ca.gov/unprocessed-ballots-status"


def outstanding_ballots_for_county(html: str, county_name: str) -> int | None:
    """Real "Estimated Total Ballots Remaining" for one real county, from
    the live Unprocessed Ballots Status page's own per-county table.
    None if that county's real row isn't on the page (never guessed) --
    e.g. the page currently covers a different election than the one
    being asked about."""
    soup = BeautifulSoup(html, "html.parser")
    headers = [th.get_text(" ", strip=True) for th in soup.select("thead th")]
    try:
        remaining_idx = next(
            i for i, h in enumerate(headers) if "estimated" in h.lower() and "remaining" in h.lower()
        )
    except StopIteration:
        return None  # the page's own real shape changed -- refuse to guess a column

    needle = county_name.strip().lower()
    for row in soup.select("tbody tr"):
        cells = row.find_all("td")
        if not cells:
            continue
        label = cells[0].get_text(" ", strip=True).lower()
        if label != needle:
            continue
        if remaining_idx >= len(cells):
            return None
        text = cells[remaining_idx].get_text(strip=True).replace(",", "")
        return int(text) if text.lstrip("-").isdigit() else None
    return None
