"""Live results providers.

CLAUDE.md calls for the AP Elections API as the standard feed, behind a
swappable `ResultsProvider` interface so another source can be substituted.
In practice AP (and Decision Desk HQ) turned out to require an enterprise
sales relationship with no self-serve key, so the default provider is
`ClarityResultsProvider` — free state Clarity Elections feeds (see
app/services/clarity_client.py) for the subset of states configured in the
`clarity_elections` table (ingestion/clarity_elections.csv). A state with no
config row there behaves identically to `UnavailableResultsProvider`: no
fabricated numbers, "data unavailable" instead. Set AP_ELECTIONS_API_KEY to
prefer `APResultsProvider` once a real subscription is in place — real AP
access, if ever obtained, is strictly more authoritative than Clarity.
"""
from __future__ import annotations

import os
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx

from app.services import clarity_client, enhanced_voting_client, kansas_client
from app.models.election import (
    ClarityCountyElection,
    ClarityElection,
    County,
    EnhancedVotingElection,
    Race,
)


@dataclass(frozen=True)
class RaceResultRecord:
    """One candidate's tally for a race, at either statewide or county granularity."""

    candidate_external_id: str  # provider's identifier for the candidate (map to our Candidate row by name/party)
    county_fips: str | None  # None => statewide/district total
    votes: int
    vote_pct: float
    pct_reporting: float
    is_final: bool
    timestamp: datetime


class ResultsProvider(ABC):
    """Interface every results source must implement."""

    @abstractmethod
    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        """Return current results for `race`, or None if unavailable.

        Returning None (rather than an empty list or placeholder numbers) is how
        a provider signals "no data" so callers can render "data unavailable"
        instead of implying zero votes were cast.
        """


class UnavailableResultsProvider(ResultsProvider):
    """Default provider: always reports data as unavailable.

    Used when no live-results subscription is configured. Never invents
    placeholder vote counts.
    """

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        return None


class APResultsProvider(ResultsProvider):
    """AP Elections API client.

    Not fully wired up yet — the AP API requires a licensed subscription and
    the exact endpoint/response contract should be confirmed against AP's
    current developer docs for the account before this is used in production.
    This class defines the shape of the integration so it can be completed
    once credentials and API docs are available.
    """

    BASE_URL = "https://api.ap.org/v2/elections"

    def __init__(self, api_key: str):
        if not api_key:
            raise ValueError("APResultsProvider requires a non-empty api_key")
        self.api_key = api_key

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        raise NotImplementedError(
            "AP Elections API integration is not implemented. Confirm the current "
            "AP API contract (auth, race/candidate ID mapping, response schema) "
            "against your subscription's docs, then implement this method."
        )


class MockResultsProvider(ResultsProvider):
    """Fixed, in-memory results for tests. Never used outside tests/dev fixtures."""

    def __init__(self, canned: dict[int, list[RaceResultRecord]] | None = None):
        self.canned = canned or {}

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        return self.canned.get(race.id)


class ClarityResultsProvider(ResultsProvider):
    """Free live-results provider backed by state Clarity Elections feeds.

    Only covers states with a row in the `clarity_elections` table
    (ingestion/clarity_elections.csv) — every other state (and every office
    type `clarity_client.match_contest` doesn't recognize) returns None,
    identical to `UnavailableResultsProvider`. `RaceResultRecord.is_final`
    is always False from this provider: precincts-reporting hitting 100%
    isn't the same thing as a race being called (recounts, outstanding
    mail/provisional ballots) — marking CALLED stays a separate decision.
    """

    # `clarity_elections` is a tiny, slow-changing config table (at most one
    # row per state) — cache it in-process instead of opening a fresh DB
    # session per race. live_updater polls every non-CALLED race whose polls
    # have closed once per cycle, which can be hundreds of races; a
    # per-race blocking round trip to a networked DB reintroduces exactly
    # the startup-hanging N+1 pattern already fixed once in live_updater.py.
    _CONFIG_CACHE_TTL_SECONDS = 60.0

    def __init__(self, session_factory, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        self._config_cache: dict[str, ClarityElection] = {}
        self._config_cache_at: float = 0.0

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=10.0)
        return self._http_client

    def _configs(self) -> dict[str, ClarityElection]:
        now = time.monotonic()
        if now - self._config_cache_at > self._CONFIG_CACHE_TTL_SECONDS:
            db = self.session_factory()
            try:
                self._config_cache = {row.state_fips: row for row in db.query(ClarityElection).all()}
            finally:
                db.close()
            self._config_cache_at = now
        return self._config_cache

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        config = self._configs().get(race.office.state_fips)
        if config is None:
            return None

        contests = await clarity_client.fetch_summary(self._client(), config.site_code, config.election_id)
        contest = clarity_client.match_contest(contests, race.office.type, race.office.district)
        if contest is None:
            return None

        now = datetime.now(timezone.utc)
        return [
            RaceResultRecord(
                candidate_external_id=choice.name,
                county_fips=None,  # Clarity's summary.json is statewide-only; no per-county breakdown here
                votes=choice.votes,
                vote_pct=choice.vote_pct,
                pct_reporting=choice.pct_reporting,
                is_final=False,
                timestamp=now,
            )
            for choice in clarity_client.contest_to_results(contest)
        ]


class EnhancedVotingResultsProvider(ResultsProvider):
    """Free live-results provider backed by state Enhanced Voting feeds
    (Virginia, Washington — see app/services/enhanced_voting_client.py).

    Only covers states with at least one row in the
    `enhanced_voting_elections` table (ingestion/enhanced_voting_elections.csv).
    A state can run more than one concurrent partisan primary the same
    night (e.g. Virginia's separate Republican/Democratic Senate primaries
    on 2026-08-04, each its own Enhanced Voting election) — a race with a
    party tries the matching config row first, falling back to any other
    row for that state (never guessing which config to use when a party
    match exists, but not giving up either when it doesn't). Statewide-only,
    like ClarityResultsProvider — no county breakdown wired up.
    """

    _CONFIG_CACHE_TTL_SECONDS = 60.0

    def __init__(self, session_factory, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        self._config_cache: dict[str, list[EnhancedVotingElection]] = {}
        self._config_cache_at: float = 0.0

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=10.0)
        return self._http_client

    def _configs(self) -> dict[str, list[EnhancedVotingElection]]:
        now = time.monotonic()
        if now - self._config_cache_at > self._CONFIG_CACHE_TTL_SECONDS:
            db = self.session_factory()
            try:
                by_state: dict[str, list[EnhancedVotingElection]] = {}
                for row in db.query(EnhancedVotingElection).all():
                    by_state.setdefault(row.state_fips, []).append(row)
                self._config_cache = by_state
            finally:
                db.close()
            self._config_cache_at = now
        return self._config_cache

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        rows = self._configs().get(race.office.state_fips)
        if not rows:
            return None

        ordered = rows
        if race.party:
            party_matches = [r for r in rows if r.party and r.party.upper() == race.party.upper()]
            if party_matches:
                ordered = party_matches

        for config in ordered:
            try:
                contests = await enhanced_voting_client.fetch_ballot_items(
                    self._client(), config.base_url, config.election_id
                )
            except httpx.HTTPError:
                continue
            contest = enhanced_voting_client.match_contest(contests, race.office.type, race.office.district)
            if contest is None:
                continue

            now = datetime.now(timezone.utc)
            return [
                RaceResultRecord(
                    candidate_external_id=choice.name,
                    county_fips=None,
                    votes=choice.votes,
                    vote_pct=choice.vote_pct,
                    pct_reporting=choice.pct_reporting,
                    is_final=False,
                    timestamp=now,
                )
                for choice in enhanced_voting_client.contest_to_results(contest)
            ]
        return None


class KansasResultsProvider(ResultsProvider):
    """Free live-results provider scraping Kansas's official results page
    (see app/services/kansas_client.py — no JSON/XML API exists behind it).

    Kansas-specific (not config-table-driven like the multi-state
    providers above) since there's exactly one URL, ever, for this state.
    The page itself only regenerates roughly every 5 minutes, so the
    parsed page is cached in-process for that long rather than re-fetched
    every poll tick.
    """

    _PAGE_CACHE_TTL_SECONDS = 240.0

    def __init__(self, http_client: httpx.AsyncClient | None = None):
        self._http_client = http_client
        self._page_cache: list | None = None
        self._page_cache_at: float = 0.0

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=15.0)
        return self._http_client

    async def _races(self) -> list:
        now = time.monotonic()
        if self._page_cache is None or now - self._page_cache_at > self._PAGE_CACHE_TTL_SECONDS:
            resp = await self._client().get(kansas_client.RESULTS_URL, headers=kansas_client.HEADERS)
            resp.raise_for_status()
            self._page_cache = kansas_client.parse_page(resp.text)
            self._page_cache_at = now
        return self._page_cache

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != "20":  # Kansas
            return None

        races = await self._races()
        matched = kansas_client.match_race(races, race.office.type, race.party, race.office.district)
        if matched is None:
            return None

        now = datetime.now(timezone.utc)
        return [
            RaceResultRecord(
                candidate_external_id=choice.name,
                county_fips=None,
                votes=choice.votes,
                vote_pct=choice.vote_pct,
                pct_reporting=choice.pct_reporting,
                is_final=False,
                timestamp=now,
            )
            for choice in kansas_client.race_to_results(matched)
        ]


def _clarity_county_url_segment(county_name: str) -> str:
    """Clarity's own county-name path segment convention — verified
    against live Michigan URLs (e.g. "Genesee", "Macomb"): strip a
    trailing "County" and turn spaces into underscores (as seen on
    multi-word counties elsewhere on the platform, e.g. "Santa_Clara")."""
    name = county_name.strip()
    if name.lower().endswith(" county"):
        name = name[: -len(" county")]
    return name.strip().replace(" ", "_")


class MichiganCountyResultsProvider(ResultsProvider):
    """Partial live-results provider for Michigan, which has no unified
    statewide results feed — each county runs its own independent Clarity
    Elections account. Only sums whatever counties have a row in the
    `clarity_county_elections` table (ingestion/clarity_county_elections.csv);
    every other Michigan county is a real, disclosed gap.

    Unlike every other provider here, this returns one RaceResultRecord
    *per configured county* (never a statewide county_fips=None row) — a
    genuine partial-county sum dressed up as "the statewide total" would
    be exactly the fabrication CLAUDE.md prohibits.
    """

    _CONFIG_CACHE_TTL_SECONDS = 60.0

    def __init__(self, session_factory, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        self._config_cache: list[tuple[ClarityCountyElection, str]] = []
        self._config_cache_at: float = 0.0

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=10.0)
        return self._http_client

    def _configs(self) -> list[tuple[ClarityCountyElection, str]]:
        now = time.monotonic()
        if now - self._config_cache_at > self._CONFIG_CACHE_TTL_SECONDS:
            db = self.session_factory()
            try:
                rows = (
                    db.query(ClarityCountyElection)
                    .join(County, County.fips == ClarityCountyElection.county_fips)
                    .filter(County.state_fips == "26")  # Michigan
                    .all()
                )
                self._config_cache = [(row, row.county.name) for row in rows]
            finally:
                db.close()
            self._config_cache_at = now
        return self._config_cache

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != "26":  # Michigan
            return None

        configs = self._configs()
        if not configs:
            return None

        now = datetime.now(timezone.utc)
        records: list[RaceResultRecord] = []
        any_matched = False
        for config, county_name in configs:
            try:
                contests = await clarity_client.fetch_county_summary(
                    self._client(), "MI", _clarity_county_url_segment(county_name),
                    config.site_code, config.election_id,
                )
            except httpx.HTTPError:
                continue

            # Michigan's primary night runs separate DEM/REP contests for
            # the same office -- pre-filter to the race's own party before
            # the shared keyword matcher, or it can't tell the two apart.
            # Verified live: the "C" contest-name field's own party framing
            # is NOT consistent across counties (Genesee: "DEM- United
            # States Senator"; Macomb: "DEM United States Senator", no
            # hyphen; Ottawa: no party in the name at all, only in CAT/"P")
            # -- so match on the contest's own per-candidate "P" party-code
            # array instead, which is present and correct in every county.
            party_contests = contests
            if race.party:
                target = race.party.upper()
                party_contests = [c for c in contests if target in (c.get("P") or [])]
                if not party_contests:
                    party_contests = contests

            contest = clarity_client.match_contest(party_contests, race.office.type, race.office.district)
            if contest is None:
                continue
            any_matched = True

            for choice in clarity_client.contest_to_results(contest):
                records.append(RaceResultRecord(
                    candidate_external_id=choice.name,
                    county_fips=config.county_fips,
                    votes=choice.votes,
                    vote_pct=choice.vote_pct,
                    pct_reporting=choice.pct_reporting,
                    is_final=False,
                    timestamp=now,
                ))

        return records if any_matched else None


class CompositeResultsProvider(ResultsProvider):
    """Dispatches to whichever configured provider actually covers a race's
    state, trying each in order and falling back to `UnavailableResultsProvider`
    (never fabricating data just because every real provider came up empty).
    """

    def __init__(self, providers: list[ResultsProvider]):
        self._providers = providers

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        for provider in self._providers:
            try:
                result = await provider.fetch_results(race)
            except httpx.HTTPError:
                continue
            if result is not None:
                return result
        return None


def get_results_provider() -> ResultsProvider:
    """Factory: picks a provider based on environment configuration."""
    api_key = os.environ.get("AP_ELECTIONS_API_KEY")
    if api_key:
        return APResultsProvider(api_key)

    from app.db import SessionLocal  # local import: avoid a module-load-time cycle with app.db

    return CompositeResultsProvider([
        ClarityResultsProvider(SessionLocal),
        EnhancedVotingResultsProvider(SessionLocal),
        KansasResultsProvider(),
        MichiganCountyResultsProvider(SessionLocal),
    ])
