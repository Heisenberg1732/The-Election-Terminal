"""Client for Connecticut's official Election Night Reporting system
(ctemspublic.pcctg.net) -- the Secretary of the State's town-by-town
results system.

Reverse-engineered against the real, live results for the Aug 11, 2026
primary (no public API docs exist): an AngularJS SPA backed by static,
versioned JSON files, not a REST API:

  GET /ng-app/data/Elections.json
      -> [{"ID": "112", "Name": "08/11/2026 -- Republican Primary", ...}, ...]
  GET /ng-app/data/election/{electionID}/Version.json
      -> {"Version": 2460}  -- bumps as the state recompiles late town returns
  GET /ng-app/data/election/{electionID}/{version}/Lookupdata.json
      -> townIds (town ID -> name), officeList (office ID -> name/type/
         district), candidateIds (candidate ID -> name/party), partyIds
  GET /ng-app/data/election/{electionID}/{version}/stateVotes_Electiondata.json
      -> {officeID: [{candID: {"V": votes, "TO": "12.34%"}}, ...]}
  GET /ng-app/data/election/{electionID}/{version}/townVotes_Electiondata.json
      -> {townID: {officeID: [{candID: {"V": ..., "TO": ...}}, ...]}}
  GET /ng-app/data/election/{electionID}/{version}/officePrecincts_Electiondata.json
      -> {officeID: "132 of 132 (100%)"}  -- precincts reporting

Office `OT` codes seen live: "SW" (statewide -- Governor, and presumably
Attorney General/Secretary of the State when a primary exists for them),
"C" (US House, `D` = district number), "S"/"A" (state Senate/Assembly --
not tracked by this app, filtered out).

Known, disclosed gap: this consolidated feed does NOT include every real,
contested primary -- confirmed live that CT's 3rd Congressional District
Republican primary (a real Lancia-vs-Irizarry contest reported in the
press) never appears in the Republican Primary election's officeList
despite the feed covering all 169 towns. Never guessed around; a race
simply absent here is left unmatched, same as civicAPI's own gap for the
same races.

Pure functions only -- no ResultsProvider/DB dependency here, so this
module is independently testable with literal JSON fixtures. See
app/services/results_provider.py's ConnecticutResultsProvider for the
adapter that wires this into the app's polling loop.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import httpx

from app.models.election import OfficeType

BASE_URL = "https://ctemspublic.pcctg.net/ng-app/data"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}


@dataclass(frozen=True)
class CTChoiceResult:
    name: str
    votes: int
    vote_pct: float  # 0-1 fraction (the feed's own "TO" field, "12.34%")
    pct_reporting: float  # 0-1 fraction, from officePrecincts_Electiondata.json


async def fetch_elections(client: httpx.AsyncClient) -> list[dict]:
    resp = await client.get(f"{BASE_URL}/Elections.json", headers=HEADERS)
    resp.raise_for_status()
    return resp.json()


def find_election_id(elections: list[dict], party: str | None, election_date_iso: str) -> str | None:
    """Match a Race's (party, election_date) to one of CT's own named
    elections, e.g. "08/11/2026 -- Republican Primary". CT names every
    election "MM/DD/YYYY -- {Party} Primary" for a primary -- never
    guessed, returns None if no election's own date+party both match.
    """
    mm, dd, yyyy = election_date_iso[5:7], election_date_iso[8:10], election_date_iso[0:4]
    date_str = f"{mm}/{dd}/{yyyy}"
    party_word = {"DEM": "Democratic", "REP": "Republican"}.get((party or "").upper())
    if party_word is None:
        if party:
            return None
        matches = [e for e in elections if (e.get("Name") or "").startswith(date_str)
                   and re.search(r"\b(general|state election)\b", e.get("Name", ""), re.I)
                   and not re.search(r"\b(primary|test|mock)\b", e.get("Name", ""), re.I)]
        return matches[0].get("ID") if len(matches) == 1 else None
    for e in elections:
        name = e.get("Name") or ""
        if name.startswith(date_str) and party_word in name and "Primary" in name:
            return e.get("ID")
    return None


async def fetch_version(client: httpx.AsyncClient, election_id: str) -> int:
    resp = await client.get(f"{BASE_URL}/election/{election_id}/Version.json", headers=HEADERS)
    resp.raise_for_status()
    return resp.json()["Version"]


async def fetch_json(client: httpx.AsyncClient, election_id: str, version: int, filename: str) -> dict:
    resp = await client.get(f"{BASE_URL}/election/{election_id}/{version}/{filename}", headers=HEADERS)
    resp.raise_for_status()
    return resp.json()


_OFFICE_TYPE_MATCHERS: dict[OfficeType, tuple[str, ...]] = {
    OfficeType.GOVERNOR: ("SW", "governor"),
    OfficeType.ATTORNEY_GENERAL: ("SW", "attorney general"),
    OfficeType.SECRETARY_OF_STATE: ("SW", "secretary of the state"),
    OfficeType.LIEUTENANT_GOVERNOR: ("SW", "lieutenant governor"),
}


def match_office(office_list: list[dict], office_type: OfficeType, district: str | None) -> str | None:
    """Best-effort match of an Office to one office ID in Lookupdata.json's
    `officeList`. Returns None (never a guess) when nothing matches --
    including every real, contested race this feed simply doesn't cover
    (see module docstring).
    """
    flat = {oid: o for entry in office_list for oid, o in entry.items()}

    if office_type == OfficeType.HOUSE:
        target_d = (district or "").lstrip("0") or "0"
        for oid, o in flat.items():
            if o.get("OT") == "C" and (o.get("D") or "").lstrip("0") == target_d:
                return oid
        return None

    matcher = _OFFICE_TYPE_MATCHERS.get(office_type)
    if matcher is None:
        return None
    ot_code, name_kw = matcher
    for oid, o in flat.items():
        if o.get("OT") == ot_code and name_kw in (o.get("NM") or "").lower():
            return oid
    return None


_PCT_RE = re.compile(r"(\d+)\s*of\s*(\d+)")


def pct_reporting_for_office(office_precincts: dict, office_id: str) -> float:
    text = office_precincts.get(office_id) or ""
    m = _PCT_RE.search(text)
    if not m:
        return 0.0
    reporting, total = int(m.group(1)), int(m.group(2))
    return (reporting / total) if total else 0.0


def _parse_vote_entries(entries: list[dict], candidate_ids: dict, pct_reporting: float) -> list[CTChoiceResult]:
    """One result per candidate. Connecticut lets several parties nominate the same person, and the feed then lists them once per party line
    (each with its own candidate id), so a candidate's total is the sum of those lines."""
    totals: dict[str, list[float]] = {}  # name -> [votes, share]
    for entry in entries:
        for cand_id, tally in entry.items():
            cand = candidate_ids.get(cand_id)
            if cand is None:
                continue
            votes_text = (tally.get("V") or "0").replace(",", "")
            votes = int(votes_text) if votes_text.isdigit() else 0
            pct_text = (tally.get("TO") or "").rstrip("%")
            try:
                vote_pct = float(pct_text) / 100.0 if pct_text else 0.0
            except ValueError:
                vote_pct = 0.0
            total = totals.setdefault(cand["NM"], [0, 0.0])
            total[0] += votes
            total[1] += vote_pct
    return [CTChoiceResult(name=name, votes=int(votes), vote_pct=min(share, 1.0), pct_reporting=pct_reporting)
            for name, (votes, share) in totals.items()]


def statewide_results(
    state_votes: dict, office_precincts: dict, candidate_ids: dict, office_id: str,
) -> list[CTChoiceResult]:
    entries = state_votes.get(office_id)
    if not entries:
        return []
    pct_reporting = pct_reporting_for_office(office_precincts, office_id)
    return _parse_vote_entries(entries, candidate_ids, pct_reporting)


def town_results(
    town_votes: dict, town_ids: dict, candidate_ids: dict, office_id: str,
) -> dict[str, list[CTChoiceResult]]:
    """Returns {town_name: [CTChoiceResult, ...]} for every town with a
    result for this office -- town-level pct_reporting isn't separately
    published by this feed, so each town's results carry pct_reporting=1.0
    (a town only appears here once its precincts have reported to the
    state at all; there's no partial-town figure to show)."""
    out = {}
    for town_id, offices in town_votes.items():
        entries = offices.get(office_id)
        if not entries:
            continue
        town_name = town_ids.get(town_id)
        if town_name is None:
            continue
        out[town_name] = _parse_vote_entries(entries, candidate_ids, pct_reporting=1.0)
    return out
