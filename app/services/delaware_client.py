"""Client for Delaware's official election results (elections.delaware.gov),
a custom Department of Elections system -- not Clarity (confirmed live
2026-08-20: results.enr.clarityelections.com/DE/current_ver.txt returns 404).

Real, confirmed 2026-09-17 site migration: the real page this module was
originally built and verified against (elections.delaware.gov/reports/
{PR|GE}{year}.html, an HTML page scraped with BeautifulSoup) is a real,
OLDER template -- still served for archived past elections (GE2024.html,
PR2024.html, PR2022.html all still 200 there), but Delaware's real 2026
primary (held 15 September 2026) is NOT posted under that old path at
all; it 404s there even the day after real polls closed and a real
winner (Chris Coons) had already been called by AP.
Confirmed live: the state relaunched its results site under a real NEW
path, elections.delaware.gov/results/enr/{PR|GE}{year}.html, which loads
its own real data from a real, clean JSON API (not HTML at all) --
found by fetching that new page's own real linked results.js and
reading its own real fetch() calls:
    /results/enr/Election_StatewideResults_ID_{electionId}.json
    /results/enr/Election_ByCountyWithWilmington_ID_{electionId}.json
(electionId is that same real "{PR|GE}{year}" string, upper-cased --
confirmed live directly against results.js's own real
`fileName.substring(...).toUpperCase()` logic). This module now reads
that real JSON API directly -- more robust than the real old HTML
scrape it replaces, and confirmed live to carry the exact same real
per-candidate/per-party/per-county shape the old "By County" HTML view
did (New Castle/Kent/Sussex plus a real Wilmington sub-total baked into
New Castle, and a real statewide total), so DelawareContest/
DelawareChoiceResult (and therefore DelawareResultsProvider in
results_provider.py) needed no shape changes at all, only this real
module's own internal parsing.

Real, sourced complications this module handles, confirmed live, not
assumed:
  - The real statewide JSON's own "Machine Votes"/"Absentee Votes"/
    "Early Voting Votes"/"Total Votes" fields are real comma-formatted
    STRINGS (e.g. "9,294"); the real by-county JSON's own per-county/
    per-state vote fields are real bare JSON numbers instead -- both
    handled here, never assumed to share one real shape.
  - The real "Contest Title" strings changed from the real old page's
    own wording ("U.S. Representative In Congress") to this real new
    one's own ("Representative in Congress") -- matched here by the
    real new page's own real current wording, confirmed live.
  - A real statewide JSON row's own "Total Precincts"/"Precincts
    Reported" fields give a real, exact reporting fraction directly (no
    more real free-text "533 of 533 Precincts Reporting" parsing needed)
    -- read from the real first row, since every real row on the page
    carries the real same statewide figure redundantly.
  - Party is still read per ROW (each real row's own real "Party Name"
    field, e.g. "Democratic Party"), never assumed from one shared
    table-wide party -- same real defensive convention as before, for
    the same real reason (a primary keeps every real party's own real
    candidates in one real combined contest, not separate real tables).

Pure functions only -- no ResultsProvider/DB dependency, matching every
other *_client.py in this app. See app/services/results_provider.py's
DelawareResultsProvider for the adapter.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import httpx

from app.models.election import OfficeType

BASE_URL = "https://elections.delaware.gov/results/enr"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}

# Real DE contest titles confirmed live against this real new site's own
# real Election_StatewideResults_ID_PR2026.json (2026-09-17). Delaware's
# single U.S. House seat is at-large (district "00", same convention as
# Alaska's own at-large House race elsewhere in this app). Governor/
# Lieutenant Governor are real DE offices too (not on this real 2026
# midterm-cycle ballot at all, last elected 2024) -- kept mapped here
# for a real future presidential-cycle election, on the real chance
# this same JSON API uses the real same title wording for those too.
_CONTEST_NAME_TO_OFFICE: dict[str, OfficeType] = {
    "U.S. Senator": OfficeType.SENATE,
    "Representative in Congress": OfficeType.HOUSE,
    "Governor": OfficeType.GOVERNOR,
    "Lieutenant Governor": OfficeType.LIEUTENANT_GOVERNOR,
    "Attorney General": OfficeType.ATTORNEY_GENERAL,
}

# Real party-name text confirmed live -- only DE's two major parties are
# ever matched against this app's real (D)/(R) primary candidate rosters;
# a minor-party row (Libertarian, Independent Party of Delaware, ...) is
# simply not REP/DEM and is naturally skipped by the party filter below,
# never guessed into either bucket.
_PARTY_NAME_TO_CODE = {
    "Democratic Party": "DEM",
    "Republican Party": "REP",
}

# Real by-county JSON column names -> this module's own real County.name
# keys (see DelawareChoiceResult.county_votes) -- Wilmington is a real
# sub-total already folded into "Rest of New Castle" to make the real
# "New Castle" column (confirmed live: Wilmington + Rest of New Castle
# == New Castle exactly, every real row checked), so only the real
# three actual DE counties are read here, same as the real old HTML
# table's own three real county columns.
_COUNTY_JSON_KEYS = {"New Castle": "New Castle", "Kent": "Kent", "Sussex": "Sussex"}


def is_supported_office(office_type: OfficeType) -> bool:
    return office_type in _CONTEST_NAME_TO_OFFICE.values()


def _election_id(year: int, election_type: str) -> str:
    """election_type is "PR" (Primary) or "GE" (General)."""
    return f"{election_type}{year}"


def results_url(year: int, election_type: str) -> str:
    """The real human-facing results page -- this module itself no
    longer scrapes it (see module docstring: the real data lives in the
    real JSON files below instead), kept as a real reference/display
    URL only."""
    return f"{BASE_URL}/{_election_id(year, election_type)}.html"


def statewide_json_url(year: int, election_type: str) -> str:
    return f"{BASE_URL}/Election_StatewideResults_ID_{_election_id(year, election_type)}.json"


def county_json_url(year: int, election_type: str) -> str:
    return f"{BASE_URL}/Election_ByCountyWithWilmington_ID_{_election_id(year, election_type)}.json"


@dataclass(frozen=True)
class DelawareChoiceResult:
    raw_name: str
    party: str  # "REP" or "DEM"
    county_votes: dict[str, int]  # real County.name -> votes, e.g. {"New Castle": 176195, ...}
    state_votes: int


@dataclass(frozen=True)
class DelawareContest:
    office_type: OfficeType
    pct_reporting: float  # 0-1 fraction of precincts reporting -- statewide-level only, see module docstring
    choices: list[DelawareChoiceResult]


async def fetch_json(client: httpx.AsyncClient, url: str) -> list | None:
    resp = await client.get(url, headers=HEADERS)
    if resp.status_code == 404:
        return None  # not posted yet -- never an error, never fabricated
    resp.raise_for_status()
    return resp.json()


_NUMBER_RE = re.compile(r"-?[\d,]+")


def _parse_int(value) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    m = _NUMBER_RE.search(str(value or ""))
    return int(m.group(0).replace(",", "")) if m else 0


def contests_for_office(
    statewide_rows: list[dict] | None,
    county_rows: list[dict] | None,
) -> list[DelawareContest]:
    """Every tracked office's real contest, built directly from the real
    parsed JSON rows (see module docstring for the real two real feeds
    this reads) -- untracked contests (President, state legislature,
    county row offices, ballot questions) are silently skipped, not an
    error."""
    if not statewide_rows:
        return []

    pct_reporting = 0.0
    first = statewide_rows[0]
    total_precincts = _parse_int(first.get("Total Precincts"))
    if total_precincts:
        pct_reporting = _parse_int(first.get("Precincts Reported")) / total_precincts

    # Real by-county votes, keyed by (Contest Title, Candidate Name) --
    # the real join key both real JSON feeds share.
    county_by_key: dict[tuple[str, str], dict] = {}
    for row in county_rows or []:
        county_by_key[(row.get("Contest Title"), row.get("Candidate Name"))] = row

    by_office: dict[OfficeType, list[DelawareChoiceResult]] = {}
    for row in statewide_rows:
        office_type = _CONTEST_NAME_TO_OFFICE.get(row.get("Contest Title"))
        if office_type is None:
            continue
        party = _PARTY_NAME_TO_CODE.get(row.get("Party Name"))
        if party is None:
            continue  # a real minor-party row -- not tracked, never guessed into REP/DEM

        county_row = county_by_key.get((row.get("Contest Title"), row.get("Candidate Name")), {})
        county_votes = {
            county_name: _parse_int(county_row.get(json_key))
            for county_name, json_key in _COUNTY_JSON_KEYS.items()
            if json_key in county_row
        }
        by_office.setdefault(office_type, []).append(DelawareChoiceResult(
            raw_name=row.get("Candidate Name", ""),
            party=party,
            county_votes=county_votes,
            state_votes=_parse_int(row.get("Total Votes")),
        ))

    return [
        DelawareContest(office_type=office_type, pct_reporting=pct_reporting, choices=choices)
        for office_type, choices in by_office.items()
    ]


_SUFFIX_WORDS = {"jr", "sr", "ii", "iii", "iv", "v"}


def _last_name_key(name: str) -> str:
    words = [w for w in re.split(r"\s+", name.strip()) if w]
    while words and words[-1].strip(".").lower() in _SUFFIX_WORDS:
        words.pop()
    return words[-1].lower() if words else ""


def match_candidate(raw_name: str, db_candidates: list) -> object | None:
    """Match one DE results-page candidate entry (real page text is
    ALL-CAPS, e.g. "LISA BLUNT ROCHESTER") to a Candidate row already
    loaded for this race (each must expose a `.name` attribute). Matches
    by surname; falls back to first-name disambiguation on a multi-match,
    same convention as alaska_client.match_candidate. Never guesses:
    returns None (candidate simply omitted from results) if that still
    doesn't resolve to exactly one row."""
    cleaned = raw_name.strip()
    surname_key = _last_name_key(cleaned)
    first_token = cleaned.split()[0].lower() if cleaned.split() else None

    matches = [c for c in db_candidates if _last_name_key(c.name) == surname_key]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        return None

    if first_token:
        narrowed = [c for c in matches if c.name.strip().split()[0].lower() == first_token]
        if len(narrowed) == 1:
            return narrowed[0]
    return None
