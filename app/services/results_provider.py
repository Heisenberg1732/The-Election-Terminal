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

from app.services import clarity_client
from app.models.election import ClarityElection, Race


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


def get_results_provider() -> ResultsProvider:
    """Factory: picks a provider based on environment configuration."""
    api_key = os.environ.get("AP_ELECTIONS_API_KEY")
    if api_key:
        return APResultsProvider(api_key)

    from app.db import SessionLocal  # local import: avoid a module-load-time cycle with app.db

    return ClarityResultsProvider(SessionLocal)
