"""Client for Florida's official 2026 Election Night Reporting site
(floridaelectionwatch.gov) -- a custom Florida Division of Elections
system, not Clarity.

Reverse-engineered against the live site (no official API docs exist).
Every statewide/congressional contest has a stable numeric contest ID that
serves a statewide-by-county results table directly at
/ContestResultsByCounty/{id}, including a real "Total:" row -- no need to
sum 67 counties by hand. Confirmed live that this ID is truly global (the
same id shows up on every county's own TrackCounty page that includes that
contest) by crawling all 67 counties and checking for zero title/party ->
id conflicts.

There's no advertised way to enumerate contest IDs without crawling; the
one fixed list this relies on (FL's 67 county codes) comes directly from
the site's own "Track By County" navigation menu, and is a static
2026-cycle constant, not something the client discovers.

The site exposes no per-contest reporting percentage (unlike Clarity's
PR/TP) -- only a per-county "Precincts Reporting" % on a separate
/CountyReportingStatus page. This client computes one voter-weighted
statewide percentage from that page and applies it to every FL contest, a
disclosed approximation rather than a fabricated per-race number.

Pure functions only -- no ResultsProvider/DB dependency, matching the
clarity_client.py/kansas_client.py convention. See
app/services/results_provider.py's FloridaResultsProvider for the adapter,
including its documented handling of FL-20's concurrent regular/special
House races.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

import httpx
from bs4 import BeautifulSoup

from app.models.election import OfficeType

BASE_URL = "https://floridaelectionwatch.gov"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}

# The site's own "Track By County" dropdown, verified live 2026-08-18 --
# fixed for the 2026 cycle. Used only to discover the contest catalog
# below, never to compute a contest id directly.
COUNTY_CODES = [
    "ALA", "BAK", "BAY", "BRA", "BRE", "BRO", "CAL", "CHA", "CIT", "CLA", "CLL", "CLM",
    "DES", "DIX", "DUV", "ESC", "FLA", "FRA", "GAD", "GIL", "GLA", "GUL", "HAM", "HAR",
    "HEN", "HER", "HIG", "HIL", "HOL", "IND", "JAC", "JEF", "LAF", "LAK", "LEE", "LEO",
    "LEV", "LIB", "MAD", "MAN", "MRN", "MRT", "DAD", "MON", "NAS", "OKA", "OKE", "ORA",
    "OSC", "PAL", "PAS", "PIN", "POL", "PUT", "SAN", "SAR", "SEM", "STJ", "STL", "SUM",
    "SUW", "TAY", "UNI", "VOL", "WAK", "WAL", "WAS",
]

_CONTEST_ROW_RE = re.compile(
    r'titleDescription">\s*([^<]+?)\s*</div>.*?<strong>\s*([^<]+?)\s*</strong>.*?ContestResultsByCounty/(\d+)',
    re.S,
)
_PARTY_LABEL_TO_CODE = {"republican": "REP", "democrat": "DEM"}
_DISTRICT_RE = re.compile(r"district (\d+)", re.IGNORECASE)

# Contest title keywords -> office type. "Representative in Congress" is
# deliberately mapped only to HOUSE, never HOUSE_SPECIAL -- the site's
# contest title text can't distinguish a regular House race from a
# concurrent special election for the same district (see FloridaResultsProvider).
_OFFICE_KEYWORDS: dict[OfficeType, tuple[str, ...]] = {
    OfficeType.GOVERNOR: ("governor",),
    OfficeType.SENATE: ("united states senator",),
    OfficeType.HOUSE: ("representative in congress",),
    OfficeType.ATTORNEY_GENERAL: ("attorney general",),
}
_SUFFIX_WORDS = {"jr", "sr", "ii", "iii", "iv", "v"}
_NICKNAME_RE = re.compile(r'\s*"([^"]+)"\s*')


@dataclass(frozen=True)
class FloridaContest:
    contest_id: str
    office_type: OfficeType
    district: str | None  # zero-padded, e.g. "06"; None for statewide races
    party: str  # "REP" or "DEM"


@dataclass(frozen=True)
class FloridaChoiceResult:
    raw_name: str  # e.g. 'Ernest "Ernie" Rivera' -- before matching to a Candidate
    votes: int


@dataclass(frozen=True)
class CountyReportingRow:
    county_name: str  # exactly as this site spells it, e.g. "Alachua", "Miami-Dade"
    registered_voters: int
    precincts_reporting_pct: float  # 0-1


def is_supported_office(office_type: OfficeType) -> bool:
    return office_type in _OFFICE_KEYWORDS


def _normalize(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower()).strip()


async def fetch_trackcounty_html(client: httpx.AsyncClient, county_code: str) -> str:
    resp = await client.get(f"{BASE_URL}/TrackCounty/{county_code}", headers=HEADERS)
    resp.raise_for_status()
    return resp.text


def parse_catalog_page(html: str) -> list[FloridaContest]:
    """Extract every (contest, party) -> contest_id triple visible on one
    county's TrackCounty page. Judicial/nonpartisan and state-legislature
    races are skipped (no office-type keyword match) -- out of this app's
    scope, not an oversight."""
    contests = []
    for m in _CONTEST_ROW_RE.finditer(html):
        title, party_label, contest_id = m.group(1).strip(), m.group(2).strip(), m.group(3)
        party = _PARTY_LABEL_TO_CODE.get(party_label.lower())
        if party is None:
            continue
        title_norm = _normalize(title)
        office_type = next(
            (ot for ot, kws in _OFFICE_KEYWORDS.items() if any(kw in title_norm for kw in kws)),
            None,
        )
        if office_type is None:
            continue
        district_match = _DISTRICT_RE.search(title)
        district = district_match.group(1).zfill(2) if district_match else None
        contests.append(FloridaContest(
            contest_id=contest_id, office_type=office_type, district=district, party=party,
        ))
    return contests


async def discover_catalog(client: httpx.AsyncClient) -> dict[tuple[OfficeType, str | None, str], FloridaContest]:
    """Crawl every county's TrackCounty page and union the results into one
    statewide contest catalog, keyed by (office_type, district, party).
    Real, necessary, one-time-per-cache-period cost (see
    FloridaResultsProvider's long TTL) -- there is no single page that
    lists every contest ID up front, and IDs aren't guessable from a
    formula (verified live: they're not simple sequential per-district
    codes)."""
    pages = await asyncio.gather(*(fetch_trackcounty_html(client, code) for code in COUNTY_CODES))
    catalog: dict[tuple[OfficeType, str | None, str], FloridaContest] = {}
    for html in pages:
        for contest in parse_catalog_page(html):
            catalog[(contest.office_type, contest.district, contest.party)] = contest
    return catalog


async def fetch_contest_html(client: httpx.AsyncClient, contest_id: str) -> str:
    resp = await client.get(f"{BASE_URL}/ContestResultsByCounty/{contest_id}", headers=HEADERS)
    resp.raise_for_status()
    return resp.text


def parse_contest_totals(html: str) -> list[FloridaChoiceResult] | None:
    """Parse the real statewide "Total:" row of a contest's by-county
    table -- the page already sums all 67 counties, so this never has to."""
    soup = BeautifulSoup(html, "html.parser")
    table = soup.select_one("table.table-county")
    if table is None:
        return None

    header_row = table.find("tr")
    if header_row is None:
        return None
    candidate_names = [th.get_text(strip=True) for th in header_row.find_all("th")[1:]]
    if not candidate_names:
        return None

    total_cells = table.select("td.totalTd")
    if len(total_cells) < len(candidate_names) + 1:
        return None
    vote_cells = total_cells[1:]  # skip the "Total:" label cell

    results = []
    for name, cell in zip(candidate_names, vote_cells):
        text = cell.get_text(strip=True).replace(",", "")
        results.append(FloridaChoiceResult(raw_name=name, votes=int(text) if text.isdigit() else 0))
    return results


def parse_contest_by_county(html: str) -> dict[str, list[FloridaChoiceResult]] | None:
    """Parse every real per-county row of the same by-county table
    parse_contest_totals reads the statewide "Total:" row from -- the site
    already breaks results down by county on this exact page, so this
    never has to be estimated or apportioned from the statewide figure.

    Keyed by the county's name exactly as this site spells it (e.g.
    "Alachua", "Miami-Dade", "St. Johns", "Desoto" -- lowercase 's', unlike
    this app's own "DeSoto" -- resolved case-insensitively by the caller,
    see FloridaResultsProvider._county_by_name). None if the results table
    itself isn't present (mirrors parse_contest_totals's own None case);
    an empty dict is a genuinely different outcome (a real table with no
    county rows) and is never conflated with "table missing".
    """
    soup = BeautifulSoup(html, "html.parser")
    table = soup.select_one("table.table-county")
    if table is None:
        return None

    header_row = table.find("tr")
    if header_row is None:
        return None
    candidate_names = [th.get_text(strip=True) for th in header_row.find_all("th")[1:]]
    if not candidate_names:
        return None

    by_county: dict[str, list[FloridaChoiceResult]] = {}
    for row in table.find_all("tr")[1:]:
        cells = row.find_all("td")
        if not cells:
            continue
        # The statewide "Total:" row's own label cell carries this class
        # (see parse_contest_totals) -- every real per-county row doesn't.
        if "totalTd" in (cells[0].get("class") or []):
            continue
        county_name = cells[0].get_text(strip=True)
        vote_cells = cells[1:]
        if not county_name or len(vote_cells) < len(candidate_names):
            continue
        results = []
        for name, cell in zip(candidate_names, vote_cells):
            text = cell.get_text(strip=True).replace(",", "")
            results.append(FloridaChoiceResult(raw_name=name, votes=int(text) if text.isdigit() else 0))
        by_county[county_name] = results
    return by_county


async def fetch_reporting_status_html(client: httpx.AsyncClient) -> str:
    resp = await client.get(f"{BASE_URL}/CountyReportingStatus", headers=HEADERS)
    resp.raise_for_status()
    return resp.text


def parse_reporting_status(html: str) -> list[CountyReportingRow]:
    soup = BeautifulSoup(html, "html.parser")
    rows = []
    for tr in soup.select("tr.reporting-row"):
        cells = tr.find_all("td")
        if len(cells) < 5:
            continue
        # cells[0] wraps the county name in a nested <a><strong><u> external
        # link to that county's own ENR site (verified live) -- get_text
        # collapses all of that to the plain name regardless.
        county_name = cells[0].get_text(strip=True)
        registered_text = cells[2].get_text(strip=True).replace(",", "")
        registered = int(registered_text) if registered_text.isdigit() else 0
        pct_text = cells[4].get_text(strip=True).rstrip("%")
        try:
            pct = float(pct_text) / 100.0
        except ValueError:
            pct = 0.0
        rows.append(CountyReportingRow(county_name=county_name, registered_voters=registered, precincts_reporting_pct=pct))
    return rows


def statewide_pct_reporting(rows: list[CountyReportingRow]) -> float:
    """Registered-voter-weighted average of every county's own reported
    precincts-reporting percentage -- the closest real approximation to a
    single statewide number this site's data supports (see module
    docstring: no genuine per-contest figure exists here)."""
    total_weight = sum(r.registered_voters for r in rows)
    if not total_weight:
        return 0.0
    weighted = sum(r.registered_voters * r.precincts_reporting_pct for r in rows)
    return weighted / total_weight


def pct_reporting_by_county(rows: list[CountyReportingRow]) -> dict[str, float]:
    """Each county's own real precincts-reporting percentage, keyed by its
    site-spelled name (same key convention as parse_contest_by_county) --
    the accurate per-county figure to pair with that county's own vote
    breakdown, rather than reusing statewide_pct_reporting's blended
    statewide approximation on every county alike (a rural county fully
    reported and a populous one barely started would otherwise show the
    identical, wrong number)."""
    return {row.county_name: row.precincts_reporting_pct for row in rows}


_TICKET_AND_RE = re.compile(r"\s+and\s+", re.IGNORECASE)


def _strip_running_mate(name: str) -> str:
    """A Florida gubernatorial ballot line is sometimes the full
    Governor/Lieutenant-Governor ticket, e.g. "David Jolly and Gwen Graham"
    (verified live 2026-08-18: FL's Governor DEM primary contest page lists
    the frontrunner exactly this way, not as two separate rows). This
    app's own Candidate rows only ever store the top-of-ticket name (no
    separate Lt. Governor candidate row exists to match the second half
    against), so only the part before " and " is a real name to match --
    without this, _last_name_key would take "Graham" (the running mate's
    surname, the LAST word of the whole ticket string) and silently fail
    to match the actual gubernatorial candidate at all, dropping every one
    of that ticket's real votes."""
    return _TICKET_AND_RE.split(name, maxsplit=1)[0].strip()


def _strip_nickname(name: str) -> tuple[str, str | None]:
    m = _NICKNAME_RE.search(name)
    if not m:
        return name.strip(), None
    return _NICKNAME_RE.sub(" ", name).strip(), m.group(1)


def _last_name_key(name: str) -> str:
    """Best-effort surname for matching -- strips a trailing generational
    suffix before taking the final token, same convention as
    alaska_client._last_name_key."""
    words = [w for w in re.split(r"\s+", name.strip()) if w]
    while words and words[-1].strip(".").lower() in _SUFFIX_WORDS:
        words.pop()
    return words[-1].lower() if words else ""


def match_candidate(raw_name: str, db_candidates: list) -> object | None:
    """Match one Florida ENR candidate entry (e.g. 'Ernest "Ernie" Rivera')
    to a Candidate row already loaded for this race (each must expose a
    `.name` attribute).

    This app's own stored Candidate.name formatting is inconsistent about
    keeping a quoted nickname (verified live: some Florida rows kept it,
    most stripped it) -- rather than guess which form is exact, match by
    surname (falling back to first-name/nickname disambiguation for a
    shared surname) and return the real Candidate.name string, exactly
    like alaska_client.match_candidate. Never guesses across an ambiguous
    surname: returns None (candidate simply omitted from results) if
    disambiguation doesn't resolve to exactly one row.
    """
    plain_name, nickname = _strip_nickname(_strip_running_mate(raw_name))
    surname_key = _last_name_key(plain_name)

    matches = [c for c in db_candidates if _last_name_key(c.name) == surname_key]
    if len(matches) == 1:
        return matches[0]
    if len(matches) <= 1:
        return None

    first_token = plain_name.split()[0].lower() if plain_name.split() else None
    if first_token:
        narrowed = [c for c in matches if c.name.lower().split()[0] == first_token]
        if len(narrowed) == 1:
            return narrowed[0]
    if nickname:
        narrowed = [c for c in matches if nickname.lower() in c.name.lower()]
        if len(narrowed) == 1:
            return narrowed[0]
    return None
