"""Client for Oklahoma's official election-night results
(results.okelections.gov -- the Oklahoma State Election Board's own live
results portal).

Reverse-engineered against the real, live site on 2026-08-20 (five days
before the state's real 2026-08-25 primary runoffs). The portal itself is
an Angular single-page app with no documented public API, but its own
bundled JS (main.*.bundle.js) makes real XHR calls against a real backend
at a base URL discovered from the page's own assets/config.json (index 1
of that file's array, confirmed live: "https://results.okelections.gov/
OKERS/"), all under an "enrapi/" prefix:

  - PUT enrapi/login/ with body {"Username": "appuser", "Password": "<key>"}
    -- returns a JSON string whose first character is a literal stray "Y"
    the site's own JS strips via .substring(1) before using the rest as a
    bearer token (see parse_login_token). This "appuser" credential is
    hardcoded directly in the site's own public client bundle, sent by
    EVERY visitor's browser automatically just to view the same public
    election results anyone can see -- not a secret, the same category as
    Virginia's Enhanced Voting API key already used elsewhere in this app
    (see enhanced_voting_client.py).
  - GET enrapi/getconfig/{electionDate} (YYYYMMDD) -- confirms whether an
    election is configured for that date (elecValid) and whether it has
    statewide (haveSWElec) and/or countywide (haveCWElec) races, plus the
    real, live county list as parallel "Options" (name) / "Values" (2-digit
    code, Oklahoma's own real alphabetical county numbering -- e.g.
    "01"=Adair, confirmed against this app's own 77-row County table for
    state_fips 40, which matches exactly) arrays -- read live via
    county_codes() rather than ever hardcoded, so a real future county-list
    change is picked up automatically.
  - GET enrapi/getelec/{electionDate}/SW/xx -- every real statewide race
    for that date, as two parallel arrays: races[i] (raceID, raceTitle
    e.g. "FOR GOVERNOR", raceTitle2 the real party -- "Republican" or
    "Democrat", note NOT "Democratic" -- and raceCandidates, real names in
    real ballot order) and results[i] (the same raceID, totalPrecincts,
    reportingPrecincts, reportingPercent, and candResults -- one per
    candidate, in the same order, each with a real totalVotes). Confirmed
    live against the real settled 2026-06-16 primary (e.g. raceID 12001
    "FOR GOVERNOR"/"Republican" listing GENTNER DRUMMOND and MIKE MAZZEI,
    both of whom are this app's own real 2026-08-25 runoff candidates for
    that seat) -- before results are certified/posted for a date, this
    same endpoint returns an empty races/results pair with a real
    "Results are not ready for publication" Message (confirmed live
    against the real 2026-08-25 runoff, five days out) -- never treated as
    an error, just "no data yet".
  - GET enrapi/getelec/{electionDate}/CW/{countyCode} -- the REAL per-
    county breakdown: the identical races/results shape as SW, but scoped
    to just that one county's own real vote totals (confirmed live: same
    raceIDs, e.g. 12001 for Governor, appear in both SW and CW/01 output,
    with CW's totalVotes genuinely smaller -- Adair County's own real
    slice of the statewide race, not a repeat of the statewide total).
    There is no single "all counties at once" mode for a statewide race;
    assembling a full real per-county picture means one CW call per real
    county (see OklahomaResultsProvider, which does this once per election
    date and shares the result across every OK race being polled that
    cycle rather than repeating it per race).

Pure functions only -- no ResultsProvider/DB/network dependency here (same
separation as every other *_client.py in this app); the actual HTTP calls
live in results_provider.py's OklahomaResultsProvider.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from app.models.election import OfficeType

BASE_URL = "https://results.okelections.gov/OKERS/"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT, "Content-Type": "application/json"}

# See module docstring: a real, public, non-secret credential embedded in
# the state's own results.okelections.gov client bundle.
LOGIN_USERNAME = "appuser"
LOGIN_PASSWORD = "X098de!22k098Mgfd"

# Oklahoma's real raceTitle2 party strings (confirmed live) -- note
# "Democrat", not "Democratic".
_PARTY_TITLE2 = {"REP": "Republican", "DEM": "Democrat"}

_OFFICE_TITLE_PREFIXES: dict[OfficeType, str] = {
    OfficeType.SENATE: "FOR UNITED STATES SENATOR",
    OfficeType.GOVERNOR: "FOR GOVERNOR",
    OfficeType.HOUSE: "FOR UNITED STATES REPRESENTATIVE DISTRICT ",
    # Confirmed live 2026-08-20 against the real 2026-08-25 statewide feed:
    # real contests titled "STATE QUESTION NO. 844 LEGISLATIVE REFERENDUM
    # NO. 378" alongside the real candidate/office races above, with the
    # same real totalVotes/candResults shape (two "candidates": "FOR THE
    # PROPOSAL - YES" / "AGAINST THE PROPOSAL - NO") -- this app's own
    # Office.district for a ballot measure already stores "State Question
    # 845" (see routes_map's own ballot-measure label convention), so
    # match_race extracts the number from that string and matches it
    # against this same real "STATE QUESTION NO. {n}" prefix rather than
    # doing a party/district-style match.
    OfficeType.BALLOT_MEASURE: "STATE QUESTION NO. ",
}


def is_supported_office(office_type: OfficeType) -> bool:
    return office_type in _OFFICE_TITLE_PREFIXES


@dataclass(frozen=True)
class OklahomaRace:
    race_id: int
    title: str  # real raceTitle, e.g. "FOR GOVERNOR"
    party_title: str  # real raceTitle2, e.g. "Republican" -- "" for a nonpartisan/all-party race
    candidates: tuple[str, ...]  # real candidate names, real ballot order


@dataclass(frozen=True)
class OklahomaRaceResult:
    race_id: int
    total_precincts: int
    reporting_precincts: int
    reporting_percent: float  # 0-1
    cand_votes: tuple[int, ...]  # same order as the paired OklahomaRace.candidates


def login_payload() -> dict:
    return {"Username": LOGIN_USERNAME, "Password": LOGIN_PASSWORD}


def parse_login_token(raw_response_text: str) -> str:
    """The login endpoint's real response body is a JSON string whose first
    character is a stray "Y" the site's own JS strips via .substring(1)
    before using the rest as the real bearer token (confirmed live)."""
    return json.loads(raw_response_text)[1:]


def county_codes(config: dict) -> dict[str, str]:
    """{real 2-digit county code: real county name}, read live from
    getconfig's own Options/Values arrays -- see module docstring."""
    counties = config.get("counties") or {}
    options = counties.get("Options") or []
    values = counties.get("Values") or []
    return {code: name for code, name in zip(values, options) if code and name}


def parse_races_and_results(data: dict) -> list[tuple[OklahomaRace, OklahomaRaceResult]]:
    """Pairs data["races"][i] with data["results"][i] by real raceID (not
    bare array index) -- defensive against the two arrays ever drifting out
    of parallel order. A race whose real candidate count and real
    candResults count disagree is dropped rather than guessed at (the same
    strict-count-match rule every *_client.py in this app applies before
    trusting a positional pairing)."""
    results_by_id = {r["raceID"]: r for r in data.get("results", [])}
    paired: list[tuple[OklahomaRace, OklahomaRaceResult]] = []
    for r in data.get("races", []):
        result = results_by_id.get(r["raceID"])
        if result is None:
            continue
        cand_names = tuple(c["candName"] for c in r.get("raceCandidates", []))
        cand_votes = tuple(cr["totalVotes"] for cr in result.get("candResults", []))
        if not cand_names or len(cand_names) != len(cand_votes):
            continue
        total_precincts = result.get("totalPrecincts") or 0
        reporting_precincts = result.get("reportingPrecincts") or 0
        paired.append((
            OklahomaRace(
                race_id=r["raceID"], title=r.get("raceTitle", ""),
                party_title=r.get("raceTitle2", ""), candidates=cand_names,
            ),
            OklahomaRaceResult(
                race_id=result["raceID"], total_precincts=total_precincts,
                reporting_precincts=reporting_precincts,
                reporting_percent=(reporting_precincts / total_precincts) if total_precincts else 0.0,
                cand_votes=cand_votes,
            ),
        ))
    return paired


def _state_question_number(text: str) -> str:
    """Digits only, e.g. "State Question 845" -> "845" -- used both for
    this app's own Office.district string and for a real API contest
    title's own text right after "STATE QUESTION NO. "."""
    return "".join(ch for ch in text if ch.isdigit())


def match_race(
    races: list[OklahomaRace], office_type: OfficeType, party: str | None, district: str | None,
) -> OklahomaRace | None:
    """Best-effort match of an Office/party/district to one real Oklahoma
    race -- None (never a guess) when the match isn't exactly one race."""
    prefix = _OFFICE_TITLE_PREFIXES.get(office_type)
    if prefix is None:
        return None

    matches = [r for r in races if r.title.strip().upper().startswith(prefix)]

    if office_type == OfficeType.HOUSE:
        d = (district or "").lstrip("0") or "0"
        matches = [
            r for r in matches
            if (r.title.strip().upper()[len(prefix):].strip().lstrip("0") or "0") == d
        ]

    if office_type == OfficeType.BALLOT_MEASURE:
        # Real title also carries a trailing "LEGISLATIVE REFERENDUM NO.
        # ###" (a different real number this app doesn't track) -- take
        # only the digits immediately after the matched prefix, not every
        # digit in the title, so that trailing number is never confused
        # for the state question's own.
        want = _state_question_number(district or "")
        matches = [
            r for r in matches
            if want and _state_question_number(r.title.strip().upper()[len(prefix):].split(" ", 1)[0]) == want
        ]

    if party:
        title2 = _PARTY_TITLE2.get(party.upper())
        if title2:
            matches = [r for r in matches if r.party_title == title2]

    if len(matches) == 1:
        return matches[0]
    return None


def _normalize_name(name: str) -> str:
    return "".join(ch for ch in name.upper() if ch.isalnum())


# A real ballot-measure "candidate" is really the choice text itself
# (confirmed live: "FOR THE PROPOSAL - YES" / "AGAINST THE PROPOSAL - NO"),
# not a person's name -- this app's own ballot-measure Candidate rows are
# just "Yes"/"No" (see ingestion/load_ballot_measures.py), so those two
# real strings need their own literal alias here rather than relying on
# _normalize_name's generic alnum-only match, which would never line up
# "FORTHEPROPOSALYES" against "YES" on its own.
_BALLOT_MEASURE_CHOICE_ALIASES = {
    "FOR THE PROPOSAL - YES": "YES",
    "AGAINST THE PROPOSAL - NO": "NO",
}


def match_candidate_names(api_names: tuple[str, ...], db_names: list[str]) -> dict[str, str]:
    """{real API candidate name: matching real DB Candidate.name}, matched
    case/punctuation-insensitively (Oklahoma's API returns names in ALL
    CAPS, e.g. "N'KIYLA JASMINE THOMAS", against this app's own stored
    "N'Kiyla Jasmine Thomas") -- an API name with no exact normalized match
    among this race's real candidates is simply omitted, never guessed."""
    by_normalized = {_normalize_name(n): n for n in db_names}
    result = {}
    for api_name in api_names:
        aliased = _BALLOT_MEASURE_CHOICE_ALIASES.get(api_name.strip().upper(), api_name)
        key = _normalize_name(aliased)
        if key in by_normalized:
            result[api_name] = by_normalized[key]
    return result
