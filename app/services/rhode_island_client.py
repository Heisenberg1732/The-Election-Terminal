"""Client for Rhode Island's official election-results system (ri.gov), a
custom state-built system -- not Clarity (confirmed live 2026-08-20:
results.enr.clarityelections.com/RI/current_ver.txt returns 404).

Reverse-engineered against the real, live data backing ri.gov/election/
results/{year}/{election_type}/ (no official API docs exist): the page's
real data lives on S3 at
  https://rigov.s3.amazonaws.com/election/results/{year}/{election_type}/statewide.json
for the statewide roll-up, and one further real per-town JSON file per
municipality at the same path, e.g. .../providence.json, keyed by the
town's name lowercased with underscores for spaces (confirmed live against
all 39 real RI municipalities via the 2022 and 2024 statewide primary
cycles). Rhode Island has no counties for election purposes -- town is
this state's real geographic drill-down unit, same convention already used
for Connecticut/Vermont/Maine in this app (see County's own docstring).

A file that hasn't been posted yet returns a real HTTP 403 "AccessDenied"
from S3 (confirmed live 2026-08-20 against the 2026 statewide primary,
which hasn't happened yet) -- NOT a 404, since this bucket doesn't allow
public key-listing. Treated identically to a 404 everywhere in this
module: "not posted yet", never an error, never a reason to fabricate.

Each contest's real JSON shape (confirmed live against 2022/2024):
  {"name": "DEM Representative in Congress District 2",
   "contest_party_designation": "DEM", "precinct_count": "207",
   "precincts_reporting": "206", "total_votes": "56102",
   "candidates": [{"name": "Seth M. Magaziner*", "party_code": "DEM",
                    "votes": "30309"}, ...]}
Party comes straight from contest_party_designation/candidate party_code --
no need to parse it out of the contest name. Office comes from the name
after stripping the leading "{PARTY} " prefix and a trailing
" District {N}" suffix, matched against a real, confirmed office-name
table (see _OFFICE_NAME_TO_TYPE). A candidate's real trailing "*" marks
them the incumbent on RI's own ballot -- stripped before matching, never
treated as part of the name.

Pure functions only -- no ResultsProvider/DB dependency, matching every
other *_client.py in this app. See app/services/results_provider.py's
RhodeIslandResultsProvider for the adapter.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import httpx

from app.models.election import OfficeType

BASE_URL = "https://rigov.s3.amazonaws.com/election/results"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}

# Real RI contest-name office portions, confirmed live against 2022/2024
# statewide primary cycles. HOUSE is district-scoped (see
# _parse_contest_name); every other office here is statewide/at-large.
_OFFICE_NAME_TO_TYPE: dict[str, OfficeType] = {
    "Senator in Congress": OfficeType.SENATE,
    "Representative in Congress": OfficeType.HOUSE,
    "Governor": OfficeType.GOVERNOR,
    "Lieutenant Governor": OfficeType.LIEUTENANT_GOVERNOR,
    "Attorney General": OfficeType.ATTORNEY_GENERAL,
    "Secretary of State": OfficeType.SECRETARY_OF_STATE,
}

_DISTRICT_RE = re.compile(r"^(.*) District (\d+)$")
_SUFFIX_WORDS = {"jr", "sr", "ii", "iii", "iv", "v"}


def is_supported_office(office_type: OfficeType) -> bool:
    return office_type in _OFFICE_NAME_TO_TYPE.values()


def town_slug(name: str) -> str:
    """Real ri.gov file-naming convention -- confirmed live against all 39
    real RI municipalities (e.g. "West Greenwich" -> "west_greenwich")."""
    return name.strip().lower().replace(" ", "_")


@dataclass(frozen=True)
class RhodeIslandChoiceResult:
    raw_name: str  # e.g. "Seth M. Magaziner*" -- real trailing "*" = incumbent
    votes: int


@dataclass(frozen=True)
class RhodeIslandContest:
    office_type: OfficeType
    party: str  # "REP" or "DEM" -- straight from contest_party_designation
    district: str | None  # e.g. "2" for a US House contest, else None
    pct_reporting: float  # 0-1 fraction of precincts reporting
    choices: list[RhodeIslandChoiceResult]


def _parse_contest_name(name: str, party: str) -> tuple[OfficeType, str | None] | None:
    """Split a real contest name like "DEM Representative in Congress
    District 2" into (office_type, district) -- None if this is a real
    contest this app doesn't track (state legislature, local offices,
    ballot questions aren't in this feed at all, but a future new
    statewide office name would land here too)."""
    prefix = f"{party} "
    if not name.startswith(prefix):
        return None
    rest = name[len(prefix):]

    district_match = _DISTRICT_RE.match(rest)
    office_name, district = (district_match.group(1), district_match.group(2)) if district_match else (rest, None)

    office_type = _OFFICE_NAME_TO_TYPE.get(office_name)
    if office_type is None:
        return None
    return office_type, district


async def fetch_results_json(client: httpx.AsyncClient, year: int, election_type: str, slug: str) -> dict | None:
    """One real results file -- either "statewide" or a real town slug (see
    town_slug). None if not posted yet (real 403 AccessDenied from this
    bucket, or a 404) -- never an error, never fabricated."""
    url = f"{BASE_URL}/{year}/{election_type}/{slug}.json"
    resp = await client.get(url, headers=HEADERS)
    if resp.status_code in (403, 404):
        return None
    resp.raise_for_status()
    return resp.json()


def contests_for_office(data: dict) -> list[RhodeIslandContest]:
    """Every tracked office's real contests from one results file (statewide
    or one town) -- untracked contests (state legislature, local races) are
    silently skipped, not an error."""
    precinct_count = int(data.get("precinct_count") or 0)
    precincts_reporting = int(data.get("precincts_reporting") or 0)
    default_pct = (precincts_reporting / precinct_count) if precinct_count else 0.0

    results = []
    for contest in data.get("contests") or []:
        party = contest.get("contest_party_designation")
        if not party:
            continue
        parsed = _parse_contest_name(contest.get("name") or "", party)
        if parsed is None:
            continue
        office_type, district = parsed

        contest_precincts = contest.get("precinct_count")
        contest_reporting = contest.get("precincts_reporting")
        if contest_precincts is not None and contest_reporting is not None and int(contest_precincts):
            pct_reporting = int(contest_reporting) / int(contest_precincts)
        else:
            pct_reporting = default_pct

        choices = [
            RhodeIslandChoiceResult(raw_name=c["name"], votes=int(c.get("votes") or 0))
            for c in contest.get("candidates") or []
        ]
        results.append(RhodeIslandContest(
            office_type=office_type, party=party, district=district,
            pct_reporting=pct_reporting, choices=choices,
        ))
    return results


def _last_name_key(name: str) -> str:
    """Best-effort surname for matching -- strips a trailing generational
    suffix and RI's own real trailing "*" incumbent marker (this app's
    Candidate names are "First [Middle] Last [Suffix]")."""
    cleaned = name.strip().rstrip("*").strip()
    words = [w for w in re.split(r"\s+", cleaned) if w]
    while words and words[-1].strip(".").lower() in _SUFFIX_WORDS:
        words.pop()
    return words[-1].lower() if words else ""


def match_candidate(raw_name: str, db_candidates: list) -> object | None:
    """Match one RI results-file candidate entry to a Candidate row already
    loaded for this race (each must expose a `.name` attribute). Matches by
    surname; falls back to first-name disambiguation on a multi-match, same
    convention as alaska_client.match_candidate. Never guesses: returns
    None (candidate simply omitted from results) if that still doesn't
    resolve to exactly one row."""
    cleaned = raw_name.strip().rstrip("*").strip()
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
