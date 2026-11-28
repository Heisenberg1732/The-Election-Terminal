"""Client for the Clarity Elections (results.enr.clarityelections.com)
election-night-reporting JSON API.

Reverse-engineered against a real, live Colorado instance (no official docs
exist): fetch `current_ver.txt` for the current data version, then fetch
that version's `summary.json`, an array of per-contest objects with
parallel `CH`/`V`/`PCT`/`W` arrays (candidate name / votes / percent /
declared-winner flag) and `PR`/`TP` (precincts reporting / total precincts).
Both endpoints require a browser-like User-Agent or the CDN returns 403.

Pure functions only — no ResultsProvider/DB dependency here, so this module
is independently testable with literal JSON fixtures. See
app/services/results_provider.py's ClarityResultsProvider for the adapter
that wires this into the app's polling loop.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

import httpx

from app.models.election import OfficeType

BASE_URL = "https://results.enr.clarityelections.com"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
# Clarity's CDN 403s requests with no/non-browser User-Agent — confirmed
# live against results.enr.clarityelections.com; not optional.
HEADERS = {"User-Agent": USER_AGENT}

# Multiple races in the same state (e.g. a Senate race and a Governor race)
# get polled in the same live_updater cycle — cache each state's summary.json
# briefly so they share one HTTP round trip instead of one each.
CACHE_TTL_SECONDS = 20
_cache: dict[tuple[str, ...], tuple[float, list[dict]]] = {}


@dataclass(frozen=True)
class ClarityChoiceResult:
    """One candidate/choice's tally within a single Clarity contest."""

    name: str
    votes: int
    vote_pct: float  # 0-1 fraction (Clarity's PCT is 0-100)
    pct_reporting: float  # 0-1 fraction of precincts reporting
    declared_winner: bool | None  # Clarity's own W flag, True only if set; never inferred


async def fetch_summary(client: httpx.AsyncClient, site_code: str, election_id: str) -> list[dict]:
    """Fetch the current contest list for a Clarity election.

    Two-step fetch (version check, then that version's summary) per
    Clarity's own API shape — there's no single stable URL for "current
    results," the version number is required and changes as new
    tabulations are published.
    """
    key = (site_code, election_id)
    now = time.monotonic()
    cached = _cache.get(key)
    if cached is not None and now - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]

    ver_resp = await client.get(f"{BASE_URL}/{site_code}/{election_id}/current_ver.txt", headers=HEADERS)
    ver_resp.raise_for_status()
    version = ver_resp.text.strip()

    summary_resp = await client.get(
        f"{BASE_URL}/{site_code}/{election_id}/{version}/json/en/summary.json", headers=HEADERS
    )
    summary_resp.raise_for_status()
    contests = summary_resp.json()

    _cache[key] = (now, contests)
    return contests


async def fetch_county_summary(
    client: httpx.AsyncClient, state_abbr: str, county_name: str, site_code: str, election_id: str
) -> list[dict]:
    """Direct summary.json fetch for a per-county Clarity instance (e.g. a
    Michigan county, which runs its own independent account rather than
    sharing one statewide site) -- skips the version-discovery step
    fetch_summary() does above. Verified live (Aug 4, 2026) that these
    per-county accounts serve the current summary.json directly at this
    path with no intervening version subfolder; same CH/V/PCT/W/TP/PR
    contest shape either way.
    """
    key = (state_abbr, county_name, site_code, election_id)
    now = time.monotonic()
    cached = _cache.get(key)
    if cached is not None and now - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]

    resp = await client.get(
        f"{BASE_URL}/{state_abbr}/{county_name}/{site_code}/{election_id}/json/en/summary.json",
        headers=HEADERS,
    )
    resp.raise_for_status()
    contests = resp.json()

    _cache[key] = (now, contests)
    return contests


async def fetch_details(client: httpx.AsyncClient, site_code: str, election_id: str) -> list[dict] | None:
    """Real per-county vote breakdown alongside the summary, for a Clarity
    election that publishes one -- confirmed live 2026-08-20 against BOTH
    South Carolina and Iowa's real 2026 sites (results.enr.clarityelections
    .com/{site_code}/{election_id}/{version}/json/details.json), so this is
    wired as a real, general Clarity capability, not a one-state special
    case. Returns None (never a guess, never an error) when this election
    doesn't publish one.

    Each entry and each of fetch_summary()'s own contest dicts share a real
    'K' key -- confirmed live 2026-08-20 against Iowa that this, not
    positional order, is the correct join: the two arrays are NOT in the
    same order (Iowa's own real contest 5, "Governor - Rep.", is real
    contest 10 here) -- joining by index instead of K silently paired
    contests with the wrong real per-county detail. See
    county_results_for_contest, which takes the matched summary contest's
    own 'K' value rather than an index. Each entry's real 'P' array is
    county names, 'V' is that county's real per-candidate vote counts (same
    order as the matching summary contest's own 'CH' list).
    """
    key = (site_code, election_id, "details")
    now = time.monotonic()
    cached = _cache.get(key)
    if cached is not None and now - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]

    ver_resp = await client.get(f"{BASE_URL}/{site_code}/{election_id}/current_ver.txt", headers=HEADERS)
    ver_resp.raise_for_status()
    version = ver_resp.text.strip()

    resp = await client.get(f"{BASE_URL}/{site_code}/{election_id}/{version}/json/details.json", headers=HEADERS)
    if resp.status_code == 404:
        contests = None
    else:
        resp.raise_for_status()
        contests = resp.json().get("Contests")

    _cache[key] = (now, contests)
    return contests


def county_results_for_contest(details_contests: list[dict], contest_key: str | None) -> list[tuple[str, list[int]]]:
    """Real per-county (county name, per-choice vote counts) pairs for ONE
    contest, matched by the real 'K' value shared with the matched summary
    contest -- see fetch_details. [] (never a guess) when contest_key is
    None or doesn't match any real entry in this election's details
    payload."""
    if not contest_key:
        return []
    detail = next((d for d in details_contests if d.get("K") == contest_key), None)
    if detail is None:
        return []
    names = detail.get("P") or []
    votes = detail.get("V") or []
    return list(zip(names, votes))


def _normalize(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s.lower())).strip()


# Keywords a contest's real-world ballot name is expected to contain for
# each office type this matcher supports. Office types with no entry here
# (BALLOT_MEASURE, OTHER_STATEWIDE, HYPOTHETICAL_MARGIN, ...) are never
# matched — best-effort only for the office types this was built/tested
# against; expand deliberately, don't guess.
_OFFICE_KEYWORDS: dict[OfficeType, tuple[str, ...]] = {
    OfficeType.GOVERNOR: ("governor",),
    OfficeType.LIEUTENANT_GOVERNOR: ("lieutenant governor",),
    OfficeType.SENATE: (
        "united states senator", "u s senator", "us senator", "united states senate",
        # South Carolina's real 2026 special-election contest label abbreviates
        # to "U.S. Senate" (no "-or" suffix) -- confirmed live 2026-08-20 --
        # a real, plausible naming convention other Clarity states could use
        # too, not SC-specific.
        "u s senate", "us senate",
    ),
    OfficeType.HOUSE: (
        "united states representative", "u s representative", "us representative",
        "united states house", "representative in congress", "u s house", "us house",
    ),
    OfficeType.ATTORNEY_GENERAL: ("attorney general",),
    OfficeType.SECRETARY_OF_STATE: ("secretary of state",),
}

_AT_LARGE_DISTRICT_VALUES = {None, "", "0", "00"}

# A contest's real, live ballot name often carries its own party suffix
# (confirmed live 2026-08-20 against South Carolina: "U.S.  Senate  - REP"
# normalizes to "...senate rep") -- separate primary contests for the same
# office run concurrently on Clarity (e.g. a state's REP and DEM Senate
# primaries both appear in the same summary.json), so without this a
# party-blind office-type match can silently return the WRONG party's
# contest for a closed-primary Race. Checked against the LAST normalized
# word only (never a bare substring check) so "representative" is never
# mistaken for the party token "rep".
_TRAILING_PARTY_WORD_TO_CODE = {
    "rep": "REP", "gop": "REP", "republican": "REP",
    "dem": "DEM", "democrat": "DEM", "democratic": "DEM",
}


def _contest_party(contest_name_norm: str) -> str | None:
    words = contest_name_norm.split()
    return _TRAILING_PARTY_WORD_TO_CODE.get(words[-1]) if words else None


def _district_matches(contest_name_norm: str, district: str) -> bool:
    d = district.lstrip("0") or "0"
    return re.search(rf"\b{re.escape(d)}\b", contest_name_norm) is not None


def match_contest(contests: list[dict], office_type: OfficeType, district: str | None, party: str | None = None) -> dict | None:
    """Best-effort match of an Office/party to one Clarity contest by name.

    Returns None (never a guess) when there's no keyword match, or more
    than one candidate contest remains ambiguous after narrowing by
    district/party — callers should log the miss rather than pick
    arbitrarily. `party` only narrows contests whose own name actually
    carries a recognizable party suffix (see _contest_party) -- a contest
    with no such suffix (e.g. a real nonpartisan/general contest) is never
    excluded just because the caller's race happens to have a party.
    """
    keywords = _OFFICE_KEYWORDS.get(office_type)
    if not keywords:
        return None

    candidates = [c for c in contests if any(kw in _normalize(c.get("C", "")) for kw in keywords)]
    if not candidates:
        return None

    if party:
        target = party.upper()
        candidates = [
            c for c in candidates
            if _contest_party(_normalize(c.get("C", ""))) in (None, target)
        ]
        if not candidates:
            return None  # every remaining contest's own name names a DIFFERENT party -- never guess

    if office_type == OfficeType.HOUSE and district not in _AT_LARGE_DISTRICT_VALUES:
        narrowed = [c for c in candidates if _district_matches(_normalize(c.get("C", "")), district)]
        if len(narrowed) != 1:
            return None
        return narrowed[0]

    if len(candidates) == 1:
        return candidates[0]
    return None


_SUFFIX_WORDS = {"jr", "sr", "ii", "iii", "iv", "v"}


def _last_name_key(name: str) -> str:
    """Best-effort surname for matching -- strips a trailing generational
    suffix before taking the final token, same convention as
    alaska_client._last_name_key / florida_client._last_name_key."""
    words = [w for w in re.split(r"\s+", name.strip()) if w]
    while words and words[-1].strip(".").lower() in _SUFFIX_WORDS:
        words.pop()
    return words[-1].lower() if words else ""


def match_candidate(raw_name: str, db_candidates: list) -> object | None:
    """Match one Clarity contest candidate name to a Candidate row already
    loaded for this race (each must expose a `.name` attribute).

    Clarity's own name sometimes drops a middle name/initial this app's
    stored Candidate.name keeps (confirmed live 2026-08-20: South
    Carolina's real feed lists "Ralph Norman" for this app's own "Ralph W
    Norman") -- matched by surname (falling back to first-name
    disambiguation for a shared surname), same convention as
    florida_client.match_candidate/alaska_client.match_candidate. Never
    guesses across an ambiguous surname: returns None (candidate simply
    omitted from results) if disambiguation doesn't resolve to exactly one
    row.
    """
    surname_key = _last_name_key(raw_name)
    matches = [c for c in db_candidates if _last_name_key(c.name) == surname_key]
    if len(matches) == 1:
        return matches[0]
    if len(matches) == 0:
        return None

    first_token = raw_name.split()[0].lower() if raw_name.split() else None
    if first_token:
        narrowed = [c for c in matches if c.name.lower().split()[0] == first_token]
        if len(narrowed) == 1:
            return narrowed[0]
    return None


def contest_to_results(contest: dict) -> list[ClarityChoiceResult]:
    """Map one Clarity contest's parallel CH/V/PCT/W arrays to per-choice results.

    pct_reporting is computed from PR/TP (precincts reporting / total
    precincts) — the only reporting-progress signal Clarity's summary
    exposes.
    """
    names = contest.get("CH") or []
    votes = contest.get("V") or []
    pcts = contest.get("PCT") or []
    winners = contest.get("W") or []
    total_precincts = contest.get("TP") or 0
    precincts_reporting = contest.get("PR") or 0
    pct_reporting = (precincts_reporting / total_precincts) if total_precincts else 0.0

    # A 0 only means "not the winner" once Clarity has actually declared
    # *someone* the winner in this contest (W has a 1 somewhere) — before
    # that, every candidate's 0 just means "not decided yet," which is the
    # same "unknown" None every other undecided candidate gets, not a
    # confirmed loss.
    any_winner_declared = any(bool(w) for w in winners)

    results = []
    for i, name in enumerate(names):
        w = winners[i] if i < len(winners) else None
        declared_winner = bool(w) if any_winner_declared and w is not None else None
        results.append(ClarityChoiceResult(
            name=name,
            votes=int(votes[i]) if i < len(votes) else 0,
            vote_pct=(float(pcts[i]) / 100.0) if i < len(pcts) else 0.0,
            pct_reporting=pct_reporting,
            declared_winner=declared_winner,
        ))
    return results
