"""Client for the Enhanced Voting (app.enhancedvoting.com-family) election-
night-reporting JSON API.

Reverse-engineered against real, live Virginia and Washington instances on
the night of the Aug 4, 2026 primary -- no official docs exist. Both states
run the identical platform end to end: `GET
{base_url}/{election_id}/ballot-items` returns a paginated `{data: [...]}`
wrapper listing every contest statewide; each contest's `name` and each
candidate's (`ballotOptions[]`) `name` is a multi-language list (filtered
here to the "en" entry -- confirmed present on both states' live responses).

Also exposes a real per-locality breakdown: `GET
{base_url}/{election_id}/ballot-items/{id}` -> `breakdownResults`, one entry
per real locality with that locality's own vote totals, per-candidate
tallies, and reporting status. Confirmed live 2026-08-18 against both real
states, with two DIFFERENT real `locality.mapFeatureId` conventions:
  - Virginia: mapFeatureId is literally the 3-digit county-code suffix of
    the real FIPS (e.g. "ACCOMACK COUNTY" -> "001" -> real fips 51001,
    "ALEXANDRIA CITY" -> "510" -> real fips 51510) -- a direct, exact
    construction, no name-matching involved at all, covering all 133 real
    Virginia counties/independent cities.
  - Washington: mapFeatureId is the county's own name instead (e.g. "King
    County" -> "KING") -- resolved by name against this app's own County
    table, same convention as florida_client's per-county matching.
See breakdown_to_localities below and
app/services/results_provider.py's EnhancedVotingResultsProvider, which
does the real DB-backed fips resolution (this module stays DB-free).

Pure functions only -- no ResultsProvider/DB dependency -- so this module is
independently testable with literal JSON fixtures. See
app/services/results_provider.py's EnhancedVotingResultsProvider for the
adapter that wires this into the app's polling loop.
"""
from __future__ import annotations

import time
import asyncio
import weakref
from dataclasses import dataclass

import httpx

import re

from app.models.election import OfficeType
from app.services.clarity_client import _normalize

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}

# Same per-source dedup clarity_client already has: on election night every
# race in a state polls the SAME ballot-items list (and the same contest
# detail) once per cycle, so without this a 40-race state hits the platform
# 40x per cycle for identical bytes. Short TTL -- never serves data older
# than one near-close poll interval.
_CACHE_TTL_SECONDS = 20.0
_cache = weakref.WeakKeyDictionary()
_inflight: dict[tuple[object, str], asyncio.Task] = {}


async def _cached_request(client, url, extract=lambda payload: payload):
    cached = _cache_get(url, client)
    if cached is not None:
        return cached
    key = (asyncio.get_running_loop(), client, url)
    task = _inflight.get(key)
    if task is None:
        async def load():
            response = await client.get(url, headers=HEADERS)
            response.raise_for_status()
            from app.services.feed_decoder import decode_response
            value = extract(await asyncio.to_thread(decode_response, response))
            _cache.setdefault(client, {})[url] = (time.monotonic(), value)
            return value
        task = asyncio.create_task(load())
        _inflight[key] = task
        def finished(done):
            if _inflight.get(key) is done:
                _inflight.pop(key, None)
            if not done.cancelled():
                done.exception()  # observe failures even if the only waiter was cancelled
        task.add_done_callback(finished)
    return await asyncio.shield(task)


def _cache_get(url: str, client):
    hit = _cache.get(client, {}).get(url)
    if hit is not None and time.monotonic() - hit[0] <= _CACHE_TTL_SECONDS:
        return hit[1]
    return None


@dataclass(frozen=True)
class EnhancedVotingChoiceResult:
    """One candidate's tally within a single Enhanced Voting contest."""

    name: str
    votes: int
    vote_pct: float  # computed -- the API never transmits a percentage field
    pct_reporting: float  # from reportingStatus.reportingUnits / totalUnits
    declared_winner: bool | None  # the API's own isWinner, True only if set; never inferred


async def fetch_ballot_items(client: httpx.AsyncClient, base_url: str, election_id: str) -> list[dict]:
    """Fetch every contest statewide for one Enhanced Voting election.

    `base_url` already includes the state segment, e.g.
    "https://enr.elections.virginia.gov/results/public/api/elections/virginia"
    or "https://results.votewa.gov/results/public/api/elections/washington".
    """
    url = f"{base_url}/{election_id}/ballot-items"
    return await _cached_request(client, url, lambda payload: payload["data"])


async def fetch_ballot_item_detail(client: httpx.AsyncClient, base_url: str, election_id: str, ballot_item_id: str) -> dict:
    """One contest's full detail, including its real per-locality
    breakdownResults -- see module docstring."""
    url = f"{base_url}/{election_id}/ballot-items/{ballot_item_id}"
    return await _cached_request(client, url)


# ---------------------------------------------------------------------------
# Georgia runs a newer version of this same platform (confirmed live
# 2026-08-20 against results.sos.ga.gov, reverse-engineered the same way as
# the shape above): a `/jurisdictions/{name}` endpoint lists every real
# election for that jurisdiction (each with a real `publicElectionId` and
# ISO `electionDate` -- see find_election_id, which matches by date rather
# than a hardcoded id so a future GA special/primary needs no code change),
# and a combined `/elections/{jurisdiction}/{electionId}/data` endpoint
# bundles that one election's real `ballotItems` (same per-contest shape
# `match_contest`/`contest_to_results` above already expect: `name`,
# `summaryResults.ballotOptions[]`, `reportingStatus`, `voteTotal`) together
# with jurisdiction/locality metadata in one response, instead of VA/WA's
# separate `/ballot-items` call. The real per-locality breakdown for one
# contest is a further `/elections/{jurisdiction}/{electionId}/data/
# ballot-item/{ballotItemId}` call, whose `ballotItemWithBreakdown.
# breakdownResults` is the SAME real shape `breakdown_to_localities` above
# already parses (`locality.mapFeatureId` is the bare county name, e.g.
# "Clayton" -- Washington's own convention, not Virginia's FIPS-suffix one).
# Georgia candidate names embed a real "(Party)" suffix and sometimes a
# quoted nickname (e.g. `Everton "EJ" Blair (Dem)`) neither VA nor WA's
# names carry -- see clean_georgia_candidate_name, used only by
# GeorgiaResultsProvider before matching against this app's own Candidate
# rows (never applied to VA/WA, whose real names have no such suffix).
# ---------------------------------------------------------------------------

async def fetch_jurisdiction(client: httpx.AsyncClient, base_url: str, jurisdiction: str) -> dict:
    return await _cached_request(client, f"{base_url}/jurisdictions/{jurisdiction}")


def find_election_id(jurisdiction_data: dict, election_date_iso: str) -> str | None:
    """The real publicElectionId whose own electionDate matches, or None if
    this jurisdiction has no election configured for that date yet (a real,
    disclosed gap, never guessed) -- see module docstring."""
    for election in jurisdiction_data.get("elections") or []:
        if election.get("electionDate") == election_date_iso:
            return election.get("publicElectionId")
    return None


# An election's date never changes once configured, so the answer is kept for the life of the process.
_election_date_cache: dict[str, str | None] = {}


async def fetch_election_date(client: httpx.AsyncClient, base_url: str, election_id: str) -> str | None:
    """The platform's own electionDate (YYYY-MM-DD) for one configured election. Lets the provider refuse to read an earlier primary's contests for a later general
    race of the same office (a state's configured elections include its August primaries)."""
    url = f"{base_url}/{election_id}"
    if url in _election_date_cache:
        return _election_date_cache[url]
    date_text = (await _cached_request(client, url) or {}).get("electionDate")
    result = str(date_text)[:10] if date_text else None
    if result:
        _election_date_cache[url] = result
    return result


async def fetch_election_data(client: httpx.AsyncClient, base_url: str, jurisdiction: str, election_id: str) -> dict:
    """The real bundled election payload -- `data["ballotItems"]` is the
    same real per-contest shape fetch_ballot_items' VA/WA response carries
    (see module docstring)."""
    return await _cached_request(client, f"{base_url}/elections/{jurisdiction}/{election_id}/data")


async def verify_general_election(client, base_url, election_id, election_date_iso):
    data = await _cached_request(client, f"{base_url}/{election_id}")
    title = data.get("name", "")
    title = title if isinstance(title, str) else _english_text(title)
    if (str(data.get("electionDate", ""))[:10] != election_date_iso
            or data.get("isProduction") is not True
            or re.search(r"\b(primary|test|mock|demo|simulation)\b", title, re.I)
            or not re.search(r"\b(general|november|state election)\b", title, re.I)):
        raise ValueError("unverified general election date/stage/environment")
    return data


async def fetch_ballot_item_breakdown(
    client: httpx.AsyncClient, base_url: str, jurisdiction: str, election_id: str, ballot_item_id: str,
) -> dict | None:
    """This one contest's real `ballotItemWithBreakdown` (pass straight to
    breakdown_to_localities) -- None if the platform has nothing for this
    ballot item yet."""
    return await _cached_request(client,
        f"{base_url}/elections/{jurisdiction}/{election_id}/data/ballot-item/{ballot_item_id}",
        extract=lambda payload: payload.get('ballotItemWithBreakdown'))


_GA_PARTY_SUFFIX_RE = re.compile(r"\s*\([^()]*\)\s*$")
_QUOTED_NICKNAME_RE = re.compile(r'\s*"[^"]*"\s*')


def clean_georgia_candidate_name(raw_name: str) -> str:
    """Strips Georgia's real trailing "(Party)" suffix and any quoted
    nickname (e.g. `Everton "EJ" Blair (Dem)` -> "Everton  Blair" ->
    "Everton Blair" after whitespace collapse) -- confirmed live against
    this app's own stored Candidate.name, which carries neither."""
    name = _GA_PARTY_SUFFIX_RE.sub("", raw_name)
    # Official general ballots append an additional incumbent marker, sometimes
    # without whitespace: "Brian Jack (I)(Rep)". It is not part of the name.
    name = re.sub(r'\s*\(I\)\s*$', '', name, flags=re.I)
    # The March special ballot uses "Shawn Harris - Dem" instead of
    # parentheses. These explicit party labels are not part of the name.
    name = re.sub(r'\s+-\s+(?:Rep|Dem|Lib|Ind)\s*$', '', name, flags=re.I)
    name = _QUOTED_NICKNAME_RE.sub(" ", name)
    return re.sub(r"\s+", " ", name).strip()


def _english_text(multi_lang: list[dict] | None) -> str:
    if not multi_lang:
        return ""
    for entry in multi_lang:
        if entry.get("languageId") == "en":
            return entry.get("text", "")
    return multi_lang[0].get("text", "")


# Keyword substrings a contest's real ballot name is expected to contain,
# after _normalize() strips punctuation/case -- covers each state's actual
# real phrasing on this shared platform (VA: "Member, United States Senate"
# / "Member, House of Representatives (5th District)"; WA: "U.S.
# Representative - Congressional District 1"; RI: "Senator in Congress" /
# "Representative in Congress District 1", confirmed live 2026-09-11 against
# electionresults.ri.gov), same best-effort/never-guess convention as
# clarity_client._OFFICE_KEYWORDS.
_OFFICE_KEYWORDS: dict[OfficeType, tuple[str, ...]] = {
    OfficeType.GOVERNOR: ("governor",),
    OfficeType.LIEUTENANT_GOVERNOR: ("lieutenant governor",),
    OfficeType.SENATE: ("united states senate", "us senate", "u s senate", "senator in congress"),
    OfficeType.HOUSE: ("house of representatives", "us representative", "u s representative", "representative in congress", "u s house", "us house"),   # "U.S. House District 1" (Utah)
    OfficeType.ATTORNEY_GENERAL: ("attorney general",),
    OfficeType.SECRETARY_OF_STATE: ("secretary of state",),
    OfficeType.STATE_LEG_UPPER: ("state senate", "state senator", "legislative senate"),
    OfficeType.STATE_LEG_LOWER: ("state house", "state representative", "state assembly", "legislative house"),
    OfficeType.BALLOT_MEASURE: ("constitutional amendment", "statewide referendum", "state question"),
}

_AT_LARGE_DISTRICT_VALUES = {None, "", "0", "00"}

# Covers both real phrasings seen live: Virginia's "(5th District)" (number
# directly followed by an ordinal suffix) and Washington's "Congressional
# District 1" (a leading "district" keyword followed by the number) --
# clarity_client's own \bN\b word-boundary check doesn't match VA's form,
# since "5th" has no word boundary between the digit and the suffix.
_DISTRICT_RE = re.compile(r"(?:district\s+(\d+))|(?:(\d+)(?:st|nd|rd|th)?\s*district)")


def _district_matches(contest_name_norm: str, district: str) -> bool:
    d = district.lstrip("0") or "0"
    for m in _DISTRICT_RE.finditer(contest_name_norm):
        found = m.group(1) or m.group(2)
        if found == d:
            return True
    return False


def match_contest(contests: list[dict], office_type: OfficeType, district: str | None) -> dict | None:
    """Best-effort match of an Office to one Enhanced Voting contest by name.

    Returns None (never a guess) when there's no keyword match, or more than
    one candidate contest remains ambiguous after narrowing by district.
    """
    keywords = _OFFICE_KEYWORDS.get(office_type)
    if not keywords:
        return None

    candidates = [c for c in contests if any(kw in _normalize(_english_text(c.get("name"))) for kw in keywords)]
    if office_type == OfficeType.HOUSE:
        # Georgia publishes US and State "House of Representatives" together.
        # Exclude the explicitly state-labelled chamber before district matching.
        candidates=[c for c in candidates if not re.search(r'\b(?:state|legislative) house\b',_normalize(_english_text(c.get('name'))))]
    # "governor" is a real substring of "lieutenant governor" -- plain
    # GOVERNOR's own keyword otherwise also matches a real "Lieutenant
    # Governor" contest, making an unambiguous single-office lookup fail
    # with a false 2-contest ambiguity. Real, confirmed live (2026-09-11,
    # Rhode Island's own "REP Governor"/"REP Lieutenant Governor" contests
    # on the same real ballot) -- GA/VA/WA never happened to hit this
    # (none run a real Lieutenant Governor primary on this same platform
    # at the same time), but the flaw is in the shared keyword table, not
    # anything RI-specific, so fixed here rather than worked around per-state.
    if office_type == OfficeType.GOVERNOR:
        lt_gov_keywords = _OFFICE_KEYWORDS[OfficeType.LIEUTENANT_GOVERNOR]
        candidates = [
            c for c in candidates
            if not any(kw in _normalize(_english_text(c.get("name"))) for kw in lt_gov_keywords)
        ]
    if not candidates:
        return None

    if office_type == OfficeType.BALLOT_MEASURE:
        identifier = re.search(r'(?:question|amendment|measure|proposition)\s*([a-z0-9]+)\b', str(district or ''), re.I)
        if not identifier:
            return None
        matches = [c for c in candidates if re.search(r'\b(?:question|amendment|measure|proposition)\s*'+re.escape(identifier[1])+r'\b', _normalize(_english_text(c.get('name'))), re.I)]
        return matches[0] if len(matches)==1 else None
    if office_type in (OfficeType.HOUSE, OfficeType.STATE_LEG_UPPER, OfficeType.STATE_LEG_LOWER) and district not in _AT_LARGE_DISTRICT_VALUES:
        narrowed = [c for c in candidates if _district_matches(_normalize(_english_text(c.get("name"))), district)]
        if len(narrowed) != 1:
            return None
        return narrowed[0]

    if len(candidates) == 1:
        return candidates[0]
    return None


@dataclass(frozen=True)
class EnhancedVotingLocalityResult:
    """One real locality's own results within a single contest -- see
    breakdown_to_localities."""

    locality_name: str  # real English locality name, e.g. "ACCOMACK COUNTY", "King County"
    map_feature_id: str  # real map-feature id -- either a 3-digit FIPS suffix (VA) or an uppercase county name (WA); see module docstring
    choices: list[EnhancedVotingChoiceResult]


def breakdown_to_localities(detail: dict) -> list[EnhancedVotingLocalityResult]:
    """Every real per-locality row from a ballot item's detail response
    (see fetch_ballot_item_detail) -- the platform's own real breakdown,
    confirmed live for both Virginia (133 real counties/independent
    cities) and Washington (a real per-county subset, whichever counties
    that specific contest is on the ballot in)."""
    results = []
    for entry in detail.get("breakdownResults") or []:
        locality = entry.get("locality") or {}
        name = _english_text(locality.get("name"))
        map_feature_id = locality.get("mapFeatureId") or ""

        reporting = entry.get("precinctReportingStatus") or {}
        total_units = reporting.get("totalUnits") or 0
        reporting_units = reporting.get("reportingUnits") or 0
        pct_reporting = (reporting_units / total_units) if total_units else 0.0

        vote_total = entry.get("voteTotal") or 0
        options = entry.get("ballotOptions") or []
        any_winner_declared = any(o.get("isWinner") for o in options)

        choices = []
        for opt in options:
            votes = int(opt.get("voteCount") or 0)
            vote_pct = (votes / vote_total) if vote_total else 0.0
            raw_winner = opt.get("isWinner")
            declared_winner = bool(raw_winner) if any_winner_declared and raw_winner is not None else None
            choices.append(EnhancedVotingChoiceResult(
                name=_english_text(opt.get("name")),
                votes=votes,
                vote_pct=vote_pct,
                pct_reporting=pct_reporting,
                declared_winner=declared_winner,
            ))
        results.append(EnhancedVotingLocalityResult(locality_name=name, map_feature_id=map_feature_id, choices=choices))
    return results


def contest_to_results(contest: dict) -> list[EnhancedVotingChoiceResult]:
    """Map one Enhanced Voting contest's ballotOptions to per-choice results."""
    options = (contest.get("summaryResults") or {}).get("ballotOptions") or []
    reporting = contest.get("reportingStatus") or {}
    total_units = reporting.get("totalUnits") or 0
    reporting_units = reporting.get("reportingUnits") or 0
    pct_reporting = (reporting_units / total_units) if total_units else 0.0

    vote_total = contest.get("voteTotal") or 0

    any_winner_declared = any(o.get("isWinner") for o in options)

    results = []
    for opt in options:
        votes = int(opt.get("voteCount") or 0)
        vote_pct = (votes / vote_total) if vote_total else 0.0
        raw_winner = opt.get("isWinner")
        declared_winner = bool(raw_winner) if any_winner_declared and raw_winner is not None else None
        results.append(EnhancedVotingChoiceResult(
            name=_english_text(opt.get("name")),
            votes=votes,
            vote_pct=vote_pct,
            pct_reporting=pct_reporting,
            declared_winner=declared_winner,
        ))
    return results
