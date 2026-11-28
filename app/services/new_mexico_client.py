"""New Mexico's own Secretary of State results, with real county-level detail for every statewide contest.

Source (confirmed live 2026-11-09): https://electionresults.sos.nm.gov/ -- "Unofficial Results, GENERAL 2026, November 3, 2026". Two real endpoints are used:

  * the statewide CSV export  /resultsCSV.aspx?text=All&type=SW&map=CTY  -- the list of statewide contests (RaceID, name, each choice and its statewide votes);
  * the site's own county-map service  https://nmresultswebservice.azurewebsites.us/NMResultsAjax.svc/GetMapData?type=SW&category=CTY&raceID=<id>&osn=0&county=0&party=0
    (the call the page's "Click on County Below" map makes) -- one row per county and choice: votes, precincts reporting, precincts total. All 33 counties, every contest.

Why this provider exists: New Mexico's Commissioner of Public Lands, State Auditor, State Treasurer, Court of Appeals and Supreme Court retention races were only ever fetched once, from civicAPI on
Nov 4 at 6% reporting, and the seven constitutional amendments / bond questions had no live source bound at all (Fox carries them without counties and the loader could not tell "Amendment 2" from
"Bond Question 2"). This reads the official feed for exactly those contests, at county level. The Senate, Governor, Attorney General, Secretary of State and House races stay on the feeds that already carry
them. Results are UNOFFICIAL until the state canvass, so no row is ever marked final here.

A contest is matched to a race by the race's own office title / measure number (never a guess): a choice that cannot be mapped to exactly one of the race's candidates makes the whole race "unavailable".
"""
from __future__ import annotations

import asyncio
import csv
import io
import re
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

import httpx
from sqlalchemy.orm import load_only

from app.models.election import County, ElectionType, OfficeType, Race
from app.services.results_provider import REPORTING_BASIS_PRECINCTS, RaceResultRecord, ResultsProvider

SITE = "https://electionresults.sos.nm.gov/"
CONTESTS_URL = SITE + "resultsCSV.aspx?text=All&type=SW&map=CTY"
SERVICE_URL = "https://nmresultswebservice.azurewebsites.us/NMResultsAjax.svc/GetMapData"
GENERAL_DATE = date(2026, 11, 3)
STATE_FIPS = "35"

# The four constitutional amendments were first seeded under their legislative resolution numbers. The official ballot text identifies each one (and the app's own titles say which subject it is):
# pocket veto / veto messages = Amendment 1 (HJR 2), school elections = Amendment 2 (SJR 1), Regents nominating committees = Amendment 3 (HJR 1), legislative compensation = Amendment 4 (HJR 5).
LEGACY_AMENDMENT_TITLES = {
    "eliminate governor's pocket veto": 1,
    "school board election timing amendment": 2,
    "board of regents nominating committees": 3,
    "legislative salary amendment": 4,
}


def fold(text: str | None) -> str:
    """Lower-case, accent-free, single-spaced."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    return re.sub(r"\s+", " ", text).strip()


def name_tokens(name: str | None) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", fold(name)) if t]


@dataclass(frozen=True)
class Choice:
    candidate_id: str
    name: str
    party: str          # "" for Yes/No questions


@dataclass
class Contest:
    race_id: int
    name: str
    choices: list[Choice] = field(default_factory=list)


@dataclass
class CountyTally:
    name: str
    votes: dict[str, int]        # candidate_id -> votes
    precincts_reporting: int
    precincts_total: int


def parse_contests(csv_text: str) -> list[Contest]:
    """The statewide contest list from the CSV export (one row per choice)."""
    contests: dict[int, Contest] = {}
    for row in csv.DictReader(io.StringIO(csv_text.lstrip("﻿"))):
        try:
            race_id = int(row["RaceID"])
        except (KeyError, ValueError):
            continue
        contest = contests.setdefault(race_id, Contest(race_id, (row.get("RaceName") or "").strip()))
        contest.choices.append(Choice(str(row.get("CandidateID") or "").strip(), (row.get("CandidateName") or "").strip(), (row.get("PartyCode") or "").strip().upper()))
    return list(contests.values())


def parse_counties(rows: list[dict]) -> list[CountyTally]:
    """County tallies from the GetMapData rows. A masked count ('*') is unknown, never zero: that county is left out rather than invented."""
    by_county: dict[str, dict] = {}
    for row in rows:
        name = (row.get("CountyName") or "").strip()
        if not name:
            continue
        entry = by_county.setdefault(name, {"votes": {}, "reporting": 0, "total": 0, "masked": False})
        raw = str(row.get("calcCandidateVotes", "")).strip()
        if raw.isdigit():
            entry["votes"][str(row.get("CandidateID") or "").strip()] = int(raw)
        else:
            entry["masked"] = True
        entry["reporting"] = int(row.get("PrecinctsReporting") or 0)
        entry["total"] = int(row.get("TotalPrecincts") or 0)
    return [CountyTally(n, e["votes"], e["reporting"], e["total"]) for n, e in by_county.items() if not e["masked"]]


def contest_for_race(race: Race, contests: list[Contest]) -> Contest | None:
    """The official contest for a race, by the race's own title / measure number; None when there is no single unambiguous match."""
    office = race.office
    if office.type == OfficeType.BALLOT_MEASURE:
        district = fold(office.district)
        match = re.fullmatch(r"(amendment|bond question) (\d+)", district)
        if match:
            kind, number = ("constitutional amendment" if match[1] == "amendment" else "bond question"), match[2]
        elif fold(office.title) in LEGACY_AMENDMENT_TITLES:
            kind, number = "constitutional amendment", str(LEGACY_AMENDMENT_TITLES[fold(office.title)])
        else:
            return None
        found = [c for c in contests if fold(c.name).startswith(f"{kind} {number}:")]
    elif office.type == OfficeType.OTHER_STATEWIDE:
        title = re.sub(r"^new mexico ", "", fold(office.title))
        retention = re.search(r" - (.+) retention$", title)
        if retention:
            judge = retention[1]
            found = [c for c in contests if "judicial retention" in fold(c.name) and f" {judge} " in f" {fold(c.name)} "]
        else:
            found = [c for c in contests if fold(c.name) == title]
    else:
        return None
    return found[0] if len(found) == 1 else None


def map_choices(race: Race, contest: Contest) -> dict[str, object] | None:
    """{official candidate id: the race's Candidate}, or None unless EVERY official choice maps to exactly one active candidate (and no two choices share one)."""
    active = [c for c in race.candidates if not c.withdrawn]
    out: dict[str, object] = {}
    for choice in contest.choices:
        if not choice.party:                                         # a Yes / No question
            want = {"yes": "YES", "no": "NO"}.get(fold(choice.name))
            hits = [c for c in active if want and (c.party or "").upper() == want]
        else:
            tokens = name_tokens(choice.name)
            hits = [c for c in active if name_tokens(c.name) == tokens or (set(name_tokens(c.name)) == set(tokens))]
            hits = [c for c in hits if (c.party or "")[:1].upper() == choice.party[:1]] or hits
        if len(hits) != 1 or hits[0] in out.values():
            return None
        out[choice.candidate_id] = hits[0]
    return out


def build_records(race: Race, contest: Contest, tallies: list[CountyTally], counties_by_name: dict[str, str], now: datetime) -> list[RaceResultRecord] | None:
    """Statewide rows (the sum of the real county tallies, so the two levels always agree) plus one row per candidate per county that has votes."""
    mapping = map_choices(race, contest)
    if mapping is None or not tallies:
        return None
    provider = f"nm_sos:{contest.race_id}"
    records: list[RaceResultRecord] = []
    state_votes = {cid: 0 for cid in mapping}
    reporting = total = 0
    for tally in tallies:
        reporting += tally.precincts_reporting
        total += tally.precincts_total
        for cid in mapping:
            state_votes[cid] += tally.votes.get(cid, 0)
    state_total = sum(state_votes.values())
    if state_total <= 0 or total <= 0:
        return None
    for cid, candidate in mapping.items():
        records.append(RaceResultRecord(
            candidate_external_id=candidate.name, county_fips=None, votes=state_votes[cid], vote_pct=state_votes[cid] / state_total, pct_reporting=reporting / total, is_final=False, timestamp=now,
            reporting_basis=REPORTING_BASIS_PRECINCTS, source_provider=provider, candidate_id=candidate.id))
    for tally in tallies:
        fips = counties_by_name.get(fold(tally.name))
        county_total = sum(tally.votes.get(cid, 0) for cid in mapping)
        if fips is None or county_total <= 0 or tally.precincts_total <= 0:
            continue
        for cid, candidate in mapping.items():
            votes = tally.votes.get(cid, 0)
            records.append(RaceResultRecord(
                candidate_external_id=candidate.name, county_fips=fips, votes=votes, vote_pct=votes / county_total, pct_reporting=tally.precincts_reporting / tally.precincts_total, is_final=False,
                timestamp=now, reporting_basis=REPORTING_BASIS_PRECINCTS, source_provider=provider, candidate_id=candidate.id))
    return records


class NewMexicoResultsProvider(ResultsProvider):
    """Official New Mexico results for the statewide contests no other live feed carries (see the module docstring). November 3, 2026 general only."""

    STATE_FIPS_COVERAGE = frozenset({STATE_FIPS})
    GENERAL_ELECTION_READY = True                        # the source is the 2026 general by construction (and the contest ids are this election's)
    CACHE_TTL_SECONDS = 90.0
    COVERED_TYPES = frozenset({OfficeType.OTHER_STATEWIDE, OfficeType.BALLOT_MEASURE})

    def __init__(self, session_factory=None, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        self._contests: tuple[float, list[Contest]] | None = None
        self._maps: dict[int, tuple[float, list[CountyTally]]] = {}
        self._locks: dict[object, asyncio.Lock] = {}
        self._counties: dict[str, str] | None = None

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=httpx.Timeout(30, connect=10), follow_redirects=True, headers={"User-Agent": "TheElectionTerminal/1.0 (public election map)", "Referer": SITE})
            self._owns_http_client = True
        return self._http_client

    def covers_race(self, race: Race) -> bool:
        return (race.office.state_fips == STATE_FIPS and race.election_type == ElectionType.GENERAL and race.election_date == GENERAL_DATE and race.office.type in self.COVERED_TYPES)

    def _county_fips(self) -> dict[str, str]:
        if self._counties is None:
            self._counties = {}
            if self.session_factory is not None:
                db = self.session_factory()
                try:
                    for county in db.query(County).options(load_only(County.fips, County.state_fips, County.name)).filter(County.state_fips == STATE_FIPS).all():
                        self._counties[fold(county.name).removesuffix(" county")] = county.fips
                finally:
                    db.close()
        return self._counties

    async def _contest_list(self) -> list[Contest]:
        async with self._locks.setdefault("contests", asyncio.Lock()):
            if self._contests is None or time.monotonic() - self._contests[0] > self.CACHE_TTL_SECONDS:
                response = await (await self._ready_client()).get(CONTESTS_URL)
                response.raise_for_status()
                self._contests = (time.monotonic(), parse_contests(response.text))
            return self._contests[1]

    async def _county_tallies(self, race_id: int) -> list[CountyTally]:
        async with self._locks.setdefault(race_id, asyncio.Lock()):                  # races polled together share ONE fetch per contest
            cached = self._maps.get(race_id)
            if cached is None or time.monotonic() - cached[0] > self.CACHE_TTL_SECONDS:
                params = {"type": "SW", "category": "CTY", "raceID": race_id, "osn": 0, "county": 0, "party": 0}
                response = await (await self._ready_client()).get(SERVICE_URL, params=params, headers={"Accept": "application/json"})
                response.raise_for_status()
                cached = (time.monotonic(), parse_counties(response.json()))
                self._maps[race_id] = cached
            return cached[1]

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if not self.covers_race(race):
            return None
        contest = contest_for_race(race, await self._contest_list())
        if contest is None:
            return None
        tallies = await self._county_tallies(contest.race_id)
        return build_records(race, contest, tallies, self._county_fips(), datetime.now(timezone.utc))
