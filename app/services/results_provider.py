"""Live results providers.

CLAUDE.md calls for the AP Elections API as the standard (paid) feed, behind a
swappable `ResultsProvider` interface so another source (a state SoS feed,
OpenElections for certified historical data, etc.) can be substituted.

No AP credentials are configured for this build. `get_results_provider()`
returns `UnavailableResultsProvider` by default, which reports "data
unavailable" rather than fabricating numbers. Set AP_ELECTIONS_API_KEY to
switch to `APResultsProvider` once a subscription is in place.
"""
from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

from app.models.election import Race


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


def get_results_provider() -> ResultsProvider:
    """Factory: picks a provider based on environment configuration."""
    api_key = os.environ.get("AP_ELECTIONS_API_KEY")
    if api_key:
        return APResultsProvider(api_key)
    return UnavailableResultsProvider()
