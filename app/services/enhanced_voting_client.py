"""Client for the Enhanced Voting (app.enhancedvoting.com-family) election-
night-reporting JSON API.

Reverse-engineered against real, live Virginia and Washington instances on
the night of the Aug 4, 2026 primary -- no official docs exist. Both states
run the identical platform end to end: `GET
{base_url}/{election_id}/ballot-items` returns a paginated `{data: [...]}`
wrapper listing every contest statewide; each contest's `name` and each
candidate's (`ballotOptions[]`) `name` is a multi-language list (filtered
here to the "en" entry -- confirmed present on both states' live responses).

Statewide-only, matching clarity_client.py's own scope: the API does expose
a per-county breakdown (`{base_url}/{election_id}/ballot-items/{id}` ->
`breakdownResults`), but wiring that up (locality-name-to-FIPS mapping) is
a separate future step, not done here.

Pure functions only -- no ResultsProvider/DB dependency -- so this module is
independently testable with literal JSON fixtures. See
app/services/results_provider.py's EnhancedVotingResultsProvider for the
adapter that wires this into the app's polling loop.
"""
from __future__ import annotations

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
    resp = await client.get(f"{base_url}/{election_id}/ballot-items", headers=HEADERS)
    resp.raise_for_status()
    return resp.json()["data"]


def _english_text(multi_lang: list[dict] | None) -> str:
    if not multi_lang:
        return ""
    for entry in multi_lang:
        if entry.get("languageId") == "en":
            return entry.get("text", "")
    return multi_lang[0].get("text", "")


# Keyword substrings a contest's real ballot name is expected to contain,
# after _normalize() strips punctuation/case -- covers both states' actual
# phrasing (VA: "Member, United States Senate" / "Member, House of
# Representatives (5th District)"; WA: "U.S. Representative - Congressional
# District 1"), same best-effort/never-guess convention as
# clarity_client._OFFICE_KEYWORDS.
_OFFICE_KEYWORDS: dict[OfficeType, tuple[str, ...]] = {
    OfficeType.GOVERNOR: ("governor",),
    OfficeType.LIEUTENANT_GOVERNOR: ("lieutenant governor",),
    OfficeType.SENATE: ("united states senate", "us senate", "u s senate"),
    OfficeType.HOUSE: ("house of representatives", "us representative", "u s representative"),
    OfficeType.ATTORNEY_GENERAL: ("attorney general",),
    OfficeType.SECRETARY_OF_STATE: ("secretary of state",),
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
    if not candidates:
        return None

    if office_type == OfficeType.HOUSE and district not in _AT_LARGE_DISTRICT_VALUES:
        narrowed = [c for c in candidates if _district_matches(_normalize(_english_text(c.get("name"))), district)]
        if len(narrowed) != 1:
            return None
        return narrowed[0]

    if len(candidates) == 1:
        return candidates[0]
    return None


def contest_to_results(contest: dict) -> list[EnhancedVotingChoiceResult]:
    """Map one Enhanced Voting contest's ballotOptions to per-choice results."""
    options = (contest.get("summaryResults") or {}).get("ballotOptions") or []
    reporting = contest.get("reportingStatus") or {}
    total_units = reporting.get("totalUnits") or 0
    reporting_units = reporting.get("reportingUnits") or 0
    pct_reporting = (reporting_units / total_units) if total_units else 0.0

    vote_total = contest.get("voteTotal") or 0

    winners = [bool(o.get("isWinner")) for o in options]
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
