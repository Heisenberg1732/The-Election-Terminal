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

import asyncio
import hashlib
import os
import re
import time
import threading
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
from datetime import datetime, timezone

import httpx
from sqlalchemy.orm import joinedload, load_only

from app.services.local_places import LOCAL_PLACE_FIPS
from app.services import (
    alaska_client, california_client, clarity_client, connecticut_client, delaware_client, enhanced_voting_client,
    florida_client, kansas_client, massachusetts_client, nbc_client, new_hampshire_client, oklahoma_client,
    rhode_island_client, wyoming_client,
)
from app.models.election import (
    ClarityCountyElection,
    ClarityElection,
    County,
    ElectionType,
    EnhancedVotingElection,
    OfficeType,
    Race,
)


# What a provider's pct_reporting actually measures -- sources genuinely
# disagree (share of precincts reporting vs. share of the expected total
# vote vs. a source that never says), and presenting one as the other
# misreads how much of the count is in (see improvements.txt's "2026
# MIDTERMS (NOV 3) - 50-STATE LIVE RESULTS PLAN", section 2a). Stored on
# every ResultSnapshot and labeled in the UI; "unknown" is the honest
# default for a provider that hasn't declared its own basis yet.
REPORTING_BASIS_PRECINCTS = "precincts"  # precincts (or equivalent reporting units) reporting / total
REPORTING_BASIS_EXPECTED_VOTE = "expected_vote"  # votes counted / the source's own expected total vote
REPORTING_BASIS_COUNTIES = "counties_reporting"  # counties with any real votes / counties (a derived fallback)
REPORTING_BASIS_UNKNOWN = "unknown"
REPORTING_BASIS_SOURCE_PROGRESS = "source_progress"  # mixed/estimated batches; never a remaining-ballot denominator
REPORTING_BASES = frozenset({
    REPORTING_BASIS_PRECINCTS, REPORTING_BASIS_EXPECTED_VOTE, REPORTING_BASIS_COUNTIES, REPORTING_BASIS_UNKNOWN, REPORTING_BASIS_SOURCE_PROGRESS,
})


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
    # The two fields below default so every existing positional constructor
    # (33 real call sites across the providers, plus fixtures) keeps working
    # unchanged -- see REPORTING_BASES above and the plan's section 2.
    reporting_basis: str = REPORTING_BASIS_UNKNOWN
    # When the SOURCE itself says it last updated (not when this app
    # fetched it -- that's `timestamp`). None when the source publishes no
    # such stamp; the UI's "last updated"/staleness signal prefers this.
    source_published_at: datetime | None = None
    candidate_id: int | None = None  # reviewed source-choice binding; names remain backward compatible
    source_provider: str | None = None
    network_call: bool = False  # the source's own decision desk has projected THIS candidate the winner (statewide/district rows only)


class ResultsProvider(ABC):
    """Interface every results source must implement."""

    # Real state FIPS codes this provider can ever return data for, or None
    # for "not declared" (treated as possibly-any-state). Lets
    # CompositeResultsProvider skip providers that can't cover a race's own
    # state without a call, and lets the coverage/ops layer answer "does ANY
    # live source cover this state?" (see state_results_coverage.py).
    STATE_FIPS_COVERAGE: frozenset[str] | None = None

    # True only for a provider that reads the election held on THE RACE'S OWN DATE (it checks the source's election date / id for race.election_date, or serves the
    # general by construction). Most bespoke providers were written against one event (a state's primary results page): handed a November general race of the same office
    # they could return that primary's numbers. CompositeResultsProvider therefore consults a provider for a GENERAL-stage race only when this is True; each provider is
    # switched on after its November general feed has been verified (improvements.txt 2026-10-22 plan, Stage C: "no state is complete from a family assumption").
    GENERAL_ELECTION_READY: bool = False

    def covers_state(self, state_fips: str) -> bool:
        return self.STATE_FIPS_COVERAGE is None or state_fips in self.STATE_FIPS_COVERAGE

    def covers_race(self, race: Race) -> bool:
        if not self.covers_state(race.office.state_fips):
            return False
        if race.office.type in {OfficeType.STATE_LEG_UPPER, OfficeType.STATE_LEG_LOWER}:
            return (race.election_type==ElectionType.GENERAL
                    and race.office.state_fips in self.state_legislative_states())
        return True

    def state_legislative_states(self) -> frozenset[str]:
        """States whose STATE LEGISLATIVE races (upper/lower chamber seats) this provider can actually serve results for. Empty by default: the live updater leaves
        thousands of legislative seats unpolled unless a provider has declared and verified support for that state's chambers."""
        return frozenset()

    def start_background_tasks(self) -> None:
        """Optional nonblocking preparation, called from the application's event loop."""

    async def _ready_client(self) -> httpx.AsyncClient:
        """Build a lazy client's TLS context without blocking HTTP handling.

        Client construction is synchronous; requests still run on their owning
        event loop. Serialize the first creation so simultaneous races cannot
        create and discard multiple clients. Injected clients stay unchanged.
        """
        client = getattr(self, "_http_client", None)
        if client is not None:
            return client
        if not hasattr(self, "_client_init_lock"):
            self._client_init_lock = threading.Lock()
        def create():
            with self._client_init_lock:
                return self._client()
        return await asyncio.to_thread(create)

    async def aclose(self) -> None:
        """Release resources this provider owns. Only an HTTP client the provider created itself (lazily, flagged `_owns_http_client`) is closed; one injected by
        a caller or test belongs to that caller and is left open. Safe to call twice."""
        client = getattr(self, "_http_client", None)
        if client is not None and getattr(self, "_owns_http_client", False):
            self._http_client = None
            self._owns_http_client = False
            await client.aclose()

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

    Real per-county detail too: many real Clarity elections publish a
    details.json alongside the summary, giving every real county's own
    per-candidate vote counts (confirmed live 2026-08-20 against BOTH South
    Carolina and Iowa's real 2026 sites -- see clarity_client.fetch_details).
    Additive on top of the statewide records above -- a county whose real
    name this app can't resolve to a County row, or an election with no
    details.json at all, simply contributes no per-county rows for it.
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
        self._config_refresh_lock = threading.Lock()
        self._counties_by_state: dict[str, dict[str, County]] = {}

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=10.0)
            self._owns_http_client = True
        return self._http_client

    def _configs(self) -> dict[str, ClarityElection]:
        with self._config_refresh_lock:
            now = time.monotonic()
            if now - self._config_cache_at > self._CONFIG_CACHE_TTL_SECONDS:
                db = self.session_factory()
                try:
                    self._config_cache = {row.state_fips: row for row in db.query(ClarityElection).all()}
                finally:
                    db.close()
                self._config_cache_at = now
            return self._config_cache

    def _counties(self, state_fips: str) -> dict[str, County]:
        if state_fips not in self._counties_by_state:
            db = self.session_factory()
            try:
                self._counties_by_state[state_fips] = {
                    county.name: county for county in db.query(County).options(load_only(County.fips, County.state_fips, County.name)).filter(County.state_fips == state_fips).all()
                }
            finally:
                db.close()
        return self._counties_by_state[state_fips]

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        config = (await asyncio.to_thread(self._configs)).get(race.office.state_fips)
        if config is None:
            return None

        contests = await clarity_client.fetch_summary((await self._ready_client()), config.site_code, config.election_id)
        contest = clarity_client.match_contest(contests, race.office.type, race.office.district, race.party)
        if contest is None:
            return None

        # Real, confirmed regression (2026-08-25): South Carolina's Clarity
        # site republishes a runoff under the exact same site_code/
        # election_id/contest "K" as its own first round -- confirmed live
        # against SC/127017, which on the Aug 25 runoff's own election day
        # still served the frozen Aug 11 first-round contest (all 10
        # original candidates, 335,555 total votes, unchanged since the
        # first round was called) with no version bump or round marker
        # distinguishing the two. match_contest matches by office+party
        # alone, so a runoff race (race.candidates holding only the two
        # real runoff finalists) silently matched that same stale contest
        # and, via match_candidate's per-choice surname lookup, picked out
        # just the two finalists' OLD first-round tallies -- read as a
        # complete, 100%-reporting result for the runoff even though the
        # runoff itself hadn't been tabulated yet. A genuine contest for
        # THIS race can never legitimately list more candidates than this
        # race's own already-ingested Candidate rows (every real candidate
        # on this exact ballot line is already loaded before results are
        # ever polled) -- a contest with materially more choices than that
        # is the unmistakable signature of a still-stale prior round, not
        # real data for the race actually being polled. Reject it outright
        # (no data, not a guess) rather than let match_candidate quietly
        # cherry-pick a stale subset.
        if len(contest.get("CH") or []) > len(race.candidates):
            return None

        # Resolved to this app's own real Candidate.name (matched by
        # surname -- see clarity_client.match_candidate) rather than
        # passed through verbatim: Clarity's own name can drop a middle
        # name/initial this app's stored name keeps, and live_updater's
        # write path only ever matches candidate_external_id by an EXACT
        # string against Candidate.name.
        now = datetime.now(timezone.utc)
        choices = clarity_client.contest_to_results(contest)
        if not choices:
            return None

        # Fetched before building any records (not after, like the
        # per-county loop below used to) so a broken top-level PR/TP
        # reading can be corrected before it's baked into every record --
        # see pct_reporting below. Best-effort only: any failure here (no
        # details.json for this election, the matched contest's index not
        # present in it) never blocks the statewide records built below.
        try:
            details_contests = await clarity_client.fetch_details((await self._ready_client()), config.site_code, config.election_id)
        except httpx.HTTPError:
            details_contests = None
        county_rows = (
            clarity_client.county_results_for_contest(details_contests, contest.get("K"))
            if details_contests is not None else []
        )

        pct_reporting = choices[0].pct_reporting
        reporting_basis = REPORTING_BASIS_PRECINCTS  # Clarity's PR/TP = precincts (reporting units) reporting
        # Real, confirmed regression this guards (2026-08-22): South
        # Carolina's real Aug 11 2026 US Senate special Republican primary
        # reports real, substantial vote totals (335,555+ real votes
        # across 10 real candidates) while Clarity's own top-level PR
        # (precincts/positions reporting) field stays stuck at 0 for this
        # one contest -- confirmed live against results.enr.clarityelections
        # .com/SC/127017 -- a real gap in South Carolina's own feed, not
        # something this app invented, and not SC-specific plumbing (any
        # Clarity election with a working details.json but a broken
        # top-level PR/TP could hit the same thing). When real recorded
        # votes exist alongside a 0%-reporting top-level reading, and real
        # per-county detail is available, this substitutes a real,
        # disclosed "counties reporting" fraction (a county counts once
        # its own real vote total is > 0) instead of leaving a genuinely
        # in-progress race looking like it hasn't started at all -- the
        # same "find a real county-level signal instead of trusting a
        # broken aggregate" principle already applied to Wyoming's own
        # "Counties Reporting" figure.
        if pct_reporting <= 0.0 and county_rows:
            total_votes = sum(c.votes for c in choices)
            counties_with_votes = sum(1 for _, county_votes in county_rows if sum(county_votes) > 0)
            if total_votes > 0 and counties_with_votes > 0:
                pct_reporting = counties_with_votes / len(county_rows)
                reporting_basis = REPORTING_BASIS_COUNTIES

        candidate_by_choice_name: dict[str, object] = {}
        records = []
        for choice in choices:
            candidate = clarity_client.match_candidate(choice.name, race.candidates)
            if candidate is None:
                continue  # a real Clarity name this app can't match to a Candidate row -- never guessed
            candidate_by_choice_name[choice.name] = candidate
            records.append(RaceResultRecord(
                candidate_external_id=candidate.name,
                county_fips=None,
                votes=choice.votes,
                vote_pct=choice.vote_pct,
                pct_reporting=pct_reporting,
                is_final=False,
                timestamp=now,
                reporting_basis=reporting_basis,
            ))
        if not records:
            return None

        # Additive real per-county detail (see class docstring).
        if county_rows:
            choice_names = [choice.name for choice in choices]
            counties = self._counties(race.office.state_fips)
            for county_name, county_votes in county_rows:
                county = counties.get(county_name)
                if county is None or len(county_votes) != len(choice_names):
                    continue  # a real county name this app can't resolve, or a shape mismatch -- never guessed
                county_total = sum(county_votes)
                if county_total <= 0:
                    continue
                for choice_name, votes in zip(choice_names, county_votes):
                    candidate = candidate_by_choice_name.get(choice_name)
                    if candidate is None:
                        continue
                    records.append(RaceResultRecord(
                        candidate_external_id=candidate.name,
                        county_fips=county.fips,
                        votes=votes,
                        vote_pct=votes / county_total,
                        pct_reporting=pct_reporting,  # the same corrected/contest-level fraction every choice shares
                        is_final=False,
                        timestamp=now,
                        reporting_basis=reporting_basis,
                    ))

        return records


class NbcSouthCarolinaSenateSpecialResultsProvider(ResultsProvider):
    """Real, live results for South Carolina's 2026 U.S. Senate special
    election runoff (Darline Graham vs. Ralph Norman), sourced from NBC
    News's real, live results API (see app/services/nbc_client.py) instead
    of ClarityResultsProvider's own SC config row.

    Real, confirmed regression this fixes (2026-08-25): South Carolina's
    Clarity site (SC/127017) republishes a runoff under the exact same
    site/election/contest identity as its own first round (see
    ClarityResultsProvider's own stale-contest guard above) -- confirmed
    live to still be serving the frozen, hours-stale Aug 11 first-round
    contest well after the Aug 25 runoff's own polls closed, with no real,
    live runoff data published there at all. NBC's own site, in contrast,
    has a real, separately live-updating page for this exact race under a
    distinct "2026-primary-special-elections" season namespace (confirmed
    live: real vote counts climbing, real percentIn advancing) that
    ClarityResultsProvider's own SC config row was never pointed at, since
    that config is generic/state-level, not race-specific. Narrowly scoped
    to this one real race (state + office + is_runoff) rather than a
    general South-Carolina-wide or NBC-wide provider -- expand deliberately
    if another SC race is later confirmed to need the same treatment, don't
    assume it generalizes.

    NBC's own isWinner/callStatus fields are deliberately never read here
    (same principle as nbc_client.py's own module docstring) -- only real
    vote counts feed into RaceResultRecord, so this app's own
    race_calling_service is what decides whether/when to call the race,
    never NBC's own editorial judgment. is_final is therefore always False
    from this provider, matching ClarityResultsProvider's own convention.
    """

    _STATE_FIPS = "45"
    STATE_FIPS_COVERAGE = frozenset({_STATE_FIPS})
    _STATE_NAME = "South Carolina"

    def __init__(self, session_factory=None):
        self.session_factory = session_factory
        self._county_by_name: dict[str, County] | None = None

    def _counties(self) -> dict[str, County]:
        if self._county_by_name is None:
            self._county_by_name = {}
            if self.session_factory is not None:
                db = self.session_factory()
                try:
                    for county in db.query(County).options(load_only(County.fips, County.state_fips, County.name)).filter(County.state_fips == self._STATE_FIPS).all():
                        self._county_by_name[county.name.strip().lower()] = county
                finally:
                    db.close()
        return self._county_by_name

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != self._STATE_FIPS:
            return None
        if race.office.type != OfficeType.SENATE:
            return None
        if not race.is_runoff:
            return None  # the special race's own first round is already CALLED/historical -- no live coverage needed

        url = nbc_client.special_election_race_url(self._STATE_NAME, race.office.type, runoff=True)
        if url is None:
            return None
        data = await asyncio.to_thread(nbc_client.fetch_race_json, url)
        if data is None:
            return None

        races = data.get("races") or []
        if not races:
            return None
        summary = races[0].get("summary") or {}
        candidates = summary.get("candidates") or []
        if not candidates:
            return None

        percent_in = summary.get("percentIn")
        pct_reporting = (percent_in / 100.0) if isinstance(percent_in, (int, float)) else 0.0

        now = datetime.now(timezone.utc)
        records: list[RaceResultRecord] = []
        total_votes = sum(c.get("votes") or 0 for c in candidates)
        for c in candidates:
            raw_name = c.get("name")
            votes = c.get("votes")
            if not raw_name or votes is None:
                continue
            candidate = clarity_client.match_candidate(raw_name, race.candidates)
            if candidate is None:
                continue  # a real NBC name this app can't match to a Candidate row -- never guessed
            records.append(RaceResultRecord(
                candidate_external_id=candidate.name, county_fips=None, votes=votes,
                vote_pct=(votes / total_votes) if total_votes else 0.0,
                pct_reporting=pct_reporting, is_final=False, timestamp=now,
            ))
        if not records:
            return None

        # Real per-county detail -- NBC's own "areas" array is exactly what
        # its own site renders its county-level choropleth from (confirmed
        # live 2026-08-25: all 46 real South Carolina counties, each with
        # its own real percentIn and real per-candidate vote counts), not a
        # guess or an apportionment of the statewide total.
        counties = self._counties()
        for area in races[0].get("areas") or []:
            county_name = area.get("name")
            if not county_name:
                continue
            county = counties.get(county_name.strip().lower())
            if county is None:
                continue  # a real NBC county name this app can't match to a County row -- never guessed
            area_percent_in = area.get("percentIn")
            area_pct_reporting = (area_percent_in / 100.0) if isinstance(area_percent_in, (int, float)) else 0.0
            area_total_votes = area.get("votes") or 0
            for c in area.get("candidates") or []:
                raw_name = c.get("name")
                votes = c.get("votes")
                if not raw_name or votes is None:
                    continue
                candidate = clarity_client.match_candidate(raw_name, race.candidates)
                if candidate is None:
                    continue
                records.append(RaceResultRecord(
                    candidate_external_id=candidate.name, county_fips=county.fips, votes=votes,
                    vote_pct=(votes / area_total_votes) if area_total_votes else 0.0,
                    pct_reporting=area_pct_reporting, is_final=False, timestamp=now,
                ))

        return records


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
    match exists, but not giving up either when it doesn't).

    Real per-county rows too: the platform's own real per-locality
    breakdown (see enhanced_voting_client.breakdown_to_localities),
    resolved to this app's real County rows either directly (Virginia's
    own real mapFeatureId IS the FIPS county-code suffix) or by name
    (Washington's mapFeatureId is the county's own name) — never guessed,
    and a per-county fetch/resolution failure never blocks the statewide
    result, same "county rows are a real, separate addition" precedent as
    AlaskaResultsProvider.
    """

    _CONFIG_CACHE_TTL_SECONDS = 60.0

    def covers_race(self, race: Race) -> bool:
        if race.office.type in {OfficeType.STATE_LEG_UPPER,OfficeType.STATE_LEG_LOWER}:
            from app.services.us_general_results import read_registry
            return race.election_type==ElectionType.GENERAL and str(race.id) in read_registry().get('official_contests',{})
        return super().covers_race(race)

    def __init__(self, session_factory, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        self._config_cache: dict[str, list[EnhancedVotingElection]] = {}
        self._config_cache_at: float = 0.0
        self._config_refresh_lock = threading.Lock()
        self._county_cache_by_state: dict[str, dict[str, County]] = {}

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=10.0)
            self._owns_http_client = True
        return self._http_client

    def _configs(self) -> dict[str, list[EnhancedVotingElection]]:
        with self._config_refresh_lock:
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

    def _counties(self, state_fips: str) -> dict[str, County]:
        # Real counties don't change mid-election-night — same
        # process-lifetime cache convention as FloridaResultsProvider's
        # _county_by_name, keyed here by both a real fips-suffix lookup and
        # a real normalized-name lookup (see _resolve_county_fips).
        if state_fips not in self._county_cache_by_state:
            db = self.session_factory()
            try:
                rows = db.query(County).options(load_only(County.fips, County.state_fips, County.name)).filter(County.state_fips == state_fips).all()
                self._county_cache_by_state[state_fips] = {c.fips: c for c in rows}
                self._county_cache_by_state[state_fips].update(
                    {c.name.strip().lower(): c for c in rows}
                )
            finally:
                db.close()
        return self._county_cache_by_state[state_fips]

    def _resolve_county_fips(self, state_fips: str, locality_name: str, map_feature_id: str) -> str | None:
        counties = self._counties(state_fips)
        # Virginia's own real convention: mapFeatureId IS the 3-digit FIPS
        # county-code suffix (confirmed live: "ACCOMACK COUNTY" -> "001" ->
        # real fips 51001) -- verified against this app's own County rows
        # rather than trusted blindly, in case some other state's real
        # mapFeatureId ever coincidentally looks numeric without meaning this.
        if map_feature_id and map_feature_id.isdigit() and len(map_feature_id) == 3:
            candidate_fips = f"{state_fips}{map_feature_id}"
            if candidate_fips in counties:
                return candidate_fips
        # Washington's own real convention: mapFeatureId is the county's own
        # name (e.g. "KING") -- and a plain name match against this app's
        # real County rows also covers Virginia's "ACCOMACK COUNTY"/
        # "ALEXANDRIA CITY" style locality names as a fallback.
        for raw in (map_feature_id, locality_name):
            normalized = raw.strip().lower()
            for suffix in (" county", " city"):
                if normalized.endswith(suffix):
                    normalized = normalized[: -len(suffix)]
                    break
            county = counties.get(normalized)
            if county is not None:
                return county.fips
        return None

    async def _county_records(
        self, state_fips: str, config: EnhancedVotingElection, contest: dict, now: datetime
    ) -> list[RaceResultRecord]:
        try:
            detail = await enhanced_voting_client.fetch_ballot_item_detail(
                (await self._ready_client()), config.base_url, config.election_id, contest["id"]
            )
        except (httpx.HTTPError, KeyError):
            return []  # a per-county detail hiccup never blocks the statewide result above

        records: list[RaceResultRecord] = []
        for locality in enhanced_voting_client.breakdown_to_localities(detail):
            county_fips = self._resolve_county_fips(state_fips, locality.locality_name, locality.map_feature_id)
            if county_fips is None:
                continue  # a real locality name/id this app can't match to a County row -- never guessed
            for choice in locality.choices:
                records.append(RaceResultRecord(
                    candidate_external_id=choice.name,
                    county_fips=county_fips,
                    votes=choice.votes,
                    vote_pct=choice.vote_pct,
                    pct_reporting=choice.pct_reporting,
                    is_final=False,
                    timestamp=now,
                    reporting_basis=REPORTING_BASIS_PRECINCTS,  # reportingUnits / totalUnits
                ))
        return records

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        rows = (await asyncio.to_thread(self._configs)).get(race.office.state_fips)
        if not rows:
            return None
        if race.election_type == ElectionType.GENERAL and race.election_date is None:
            return None

        ordered = rows
        if race.election_type==ElectionType.GENERAL:
            from app.services.us_general_results import read_registry
            pinned=read_registry().get('official_contests',{}).get(str(race.id))
            if pinned:
                ordered=[row for row in rows if row.base_url==pinned['base_url'] and row.election_id==pinned['election_id']]
        if race.party:
            party_matches = [r for r in rows if r.party and r.party.upper() == race.party.upper()]
            if party_matches:
                ordered = party_matches

        for config in ordered:
            if race.election_type == ElectionType.GENERAL:
                try:
                    await enhanced_voting_client.verify_general_election((await self._ready_client()), config.base_url, config.election_id, race.election_date.isoformat())
                except (httpx.HTTPError, ValueError):
                    continue
            # A state keeps its earlier primaries configured; a race is only ever read from the election held on ITS date, never from another stage's contest of the
            # same office (an unknown date -- platform unreachable or no date field -- falls through to the contest fetch below, which fails the same way).
            try:
                election_date = await enhanced_voting_client.fetch_election_date((await self._ready_client()), config.base_url, config.election_id)
            except (httpx.HTTPError, ValueError):
                election_date = None
            if race.election_type == ElectionType.GENERAL and not election_date:
                continue
            if election_date and race.election_date and election_date != race.election_date.isoformat():
                continue
            try:
                contests = await enhanced_voting_client.fetch_ballot_items(
                    (await self._ready_client()), config.base_url, config.election_id
                )
            except httpx.HTTPError:
                continue
            if race.election_type == ElectionType.GENERAL:
                from app.services.us_general_results import official_contest
                contest = official_contest(race, config, contests)
            else:
                contest = None
            contest = contest or await asyncio.to_thread(enhanced_voting_client.match_contest, contests, race.office.type, race.office.district)
            if contest is None:
                continue

            now = datetime.now(timezone.utc)
            records = [
                RaceResultRecord(
                    candidate_external_id=choice.name,
                    county_fips=None,
                    votes=choice.votes,
                    vote_pct=choice.vote_pct,
                    pct_reporting=choice.pct_reporting,
                    is_final=False,
                    timestamp=now,
                    reporting_basis=REPORTING_BASIS_PRECINCTS,  # reportingUnits / totalUnits
                )
                for choice in enhanced_voting_client.contest_to_results(contest)
            ]
            if not records:
                continue
            records.extend(await self._county_records(race.office.state_fips, config, contest, now))
            return records
        return None


class KansasResultsProvider(ResultsProvider):
    """Free live-results provider scraping Kansas's official results page
    (see app/services/kansas_client.py — no JSON/XML API exists behind it).

    Kansas-specific (not config-table-driven like the multi-state
    providers above) since there's exactly one URL, ever, for this state.
    The page itself only regenerates roughly every 5 minutes, so the
    parsed page is cached in-process for that long rather than re-fetched
    every poll tick.

    Real per-county rows too, from the SAME single page fetch (no extra
    network round trip) -- the page embeds a real per-county breakdown for
    the races that have one (see kansas_client's module docstring for which
    races do and don't; a real, disclosed per-race gap for the ones that
    don't, resolved to this app's own County rows by real county name.
    """

    _PAGE_CACHE_TTL_SECONDS = 240.0

    STATE_FIPS_COVERAGE = frozenset({"20"})

    def __init__(self, http_client: httpx.AsyncClient | None = None, session_factory=None):
        self._http_client = http_client
        self._page_cache: list | None = None
        self._page_cache_at: float = 0.0
        self.session_factory = session_factory
        self._county_by_name: dict[str, County] | None = None

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=15.0)
            self._owns_http_client = True
        return self._http_client

    async def _races(self) -> list:
        now = time.monotonic()
        if self._page_cache is None or now - self._page_cache_at > self._PAGE_CACHE_TTL_SECONDS:
            resp = await (await self._ready_client()).get(kansas_client.RESULTS_URL, headers=kansas_client.HEADERS)
            resp.raise_for_status()
            self._page_cache = kansas_client.parse_page(resp.text)
            self._page_cache_at = now
        return self._page_cache

    def _counties(self) -> dict[str, County]:
        # Real Kansas counties don't change mid-election-night -- same
        # process-lifetime cache convention as FloridaResultsProvider's
        # _county_by_name.
        if self._county_by_name is None:
            if self.session_factory is None:
                self._county_by_name = {}
            else:
                db = self.session_factory()
                try:
                    rows = db.query(County).options(load_only(County.fips, County.state_fips, County.name)).filter(County.state_fips == "20").all()
                    self._county_by_name = {c.name.strip().lower(): c for c in rows}
                finally:
                    db.close()
        return self._county_by_name

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != "20":  # Kansas
            return None

        races = await self._races()
        matched = kansas_client.match_race(races, race.office.type, race.party, race.office.district)
        if matched is None:
            return None

        now = datetime.now(timezone.utc)
        records = [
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
        if not records:
            return None

        county_results = kansas_client.race_to_county_results(matched)
        # Real per-county total (summed across every candidate's own real
        # county row, from this same real breakdown -- never the statewide
        # total, which would misrepresent a partially-reported county).
        county_totals: dict[str, int] = {}
        for county_rows in county_results.values():
            for row in county_rows:
                county_totals[row.county_name] = county_totals.get(row.county_name, 0) + row.votes

        counties = self._counties()
        for candidate_name, county_rows in county_results.items():
            for row in county_rows:
                county = counties.get(row.county_name.strip().lower())
                if county is None:
                    continue  # a real county name this app can't match to a County row -- never guessed
                county_total = county_totals.get(row.county_name, 0)
                records.append(RaceResultRecord(
                    candidate_external_id=candidate_name,
                    county_fips=county.fips,
                    votes=row.votes,
                    vote_pct=(row.votes / county_total) if county_total else 0.0,
                    pct_reporting=row.pct_reporting,
                    is_final=False,
                    timestamp=now,
                ))
        return records


class AlaskaResultsProvider(ResultsProvider):
    """Live-results provider for Alaska's official Election Night
    Reporting feed (elections.alaska.gov/enr26/ -- see
    app/services/alaska_client.py). Alaska-specific (like
    KansasResultsProvider/ConnecticutResultsProvider) since it's one fixed
    state-run system for the 2026 cycle, not a shared multi-state vendor.

    Statewide totals come from statewide.js (a real-time summary with no
    geographic breakdown of its own). County-level rows (RaceResultRecord.
    county_fips) come from a SEPARATE real source, the site's own
    per-precinct results CSV -- attributed to Alaska's real State House
    Districts (AlaskaHouseDistrict.district_number) via each precinct's own
    real Pct_Id district prefix, not geometry -- see alaska_client's module
    docstring and district_choice_results for the full derivation. This
    also naturally covers the district-level absentee/overseas rows a
    borough-geometry match could never attribute to one county: they're
    already a real, complete district number on their own.
    """

    _CONTESTS_CACHE_TTL_SECONDS = 60.0

    STATE_FIPS_COVERAGE = frozenset({"02"})

    def __init__(self, http_client: httpx.AsyncClient | None = None):
        self._http_client = http_client
        self._contests_cache: list[alaska_client.AlaskaContest] | None = None
        self._contests_cache_at: float = 0.0
        self._precinct_rows_cache: list[alaska_client.PrecinctChoiceRow] | None = None
        self._precinct_rows_cache_at: float = 0.0
        self._state_house_cache: dict[str, alaska_client.AlaskaContest] | None = None
        self._state_house_cache_at: float = 0.0
        self._state_house_general_cache: dict[str, alaska_client.AlaskaContest] | None = None
        self._state_house_general_cache_at: float = 0.0
        self._general_contests_cache: list[alaska_client.AlaskaContest] | None = None
        self._general_contests_cache_at: float = 0.0
        self._general_precinct_rows_cache: list[alaska_client.PrecinctChoiceRow] | None = None
        self._general_precinct_rows_cache_at: float = 0.0

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=15.0, verify=alaska_client.ssl_context())
            self._owns_http_client = True
        return self._http_client

    async def _contests(self) -> list[alaska_client.AlaskaContest]:
        now = time.monotonic()
        if self._contests_cache is None or now - self._contests_cache_at > self._CONTESTS_CACHE_TTL_SECONDS:
            data = await alaska_client.fetch_statewide((await self._ready_client()))
            self._contests_cache = alaska_client.contests_for_office(data)
            self._contests_cache_at = now
        return self._contests_cache

    async def _general_contests(self) -> list[alaska_client.AlaskaContest]:
        now = time.monotonic()
        if self._general_contests_cache is None or now - self._general_contests_cache_at > self._CONTESTS_CACHE_TTL_SECONDS:
            data = await alaska_client.fetch_statewide((await self._ready_client()), general=True)
            self._general_contests_cache = alaska_client.contests_for_office(data)
            self._general_contests_cache_at = now
        return self._general_contests_cache

    async def _general_precinct_rows(self) -> list[alaska_client.PrecinctChoiceRow]:
        now = time.monotonic()
        if self._general_precinct_rows_cache is None or now - self._general_precinct_rows_cache_at > self._CONTESTS_CACHE_TTL_SECONDS:
            csv_text = await alaska_client.fetch_precinct_csv((await self._ready_client()), general=True)
            self._general_precinct_rows_cache = alaska_client.parse_precinct_csv(csv_text)
            self._general_precinct_rows_cache_at = now
        return self._general_precinct_rows_cache

    async def _precinct_rows(self) -> list[alaska_client.PrecinctChoiceRow]:
        now = time.monotonic()
        if self._precinct_rows_cache is None or now - self._precinct_rows_cache_at > self._CONTESTS_CACHE_TTL_SECONDS:
            csv_text = await alaska_client.fetch_precinct_csv((await self._ready_client()))
            self._precinct_rows_cache = alaska_client.parse_precinct_csv(csv_text)
            self._precinct_rows_cache_at = now
        return self._precinct_rows_cache

    async def _state_house_general_contests(self) -> dict[str, alaska_client.AlaskaContest]:
        """The November general's own feed (alaska_client.GENERAL_BASE_URL), cached separately from the primary's."""
        now = time.monotonic()
        if self._state_house_general_cache is None or now - self._state_house_general_cache_at > self._CONTESTS_CACHE_TTL_SECONDS:
            data = await alaska_client.fetch_statewide((await self._ready_client()), general=True)
            self._state_house_general_cache = alaska_client.state_house_contests(data)
            self._state_house_general_cache_at = now
        return self._state_house_general_cache

    async def _state_house_contests(self) -> dict[str, alaska_client.AlaskaContest]:
        # Shares statewide.js's own cache/TTL with _contests -- same real
        # feed, no reason to fetch it twice. Kept as its own cache slot
        # (not merged into _contests_cache) since the shape is different
        # (dict-by-district, not a flat list) and the two are read by two
        # genuinely different callers below.
        now = time.monotonic()
        if self._state_house_cache is None or now - self._state_house_cache_at > self._CONTESTS_CACHE_TTL_SECONDS:
            data = await alaska_client.fetch_statewide((await self._ready_client()))
            self._state_house_cache = alaska_client.state_house_contests(data)
            self._state_house_cache_at = now
        return self._state_house_cache

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != "02":  # Alaska
            return None

        if race.office.type == OfficeType.STATE_HOUSE:
            return await self._fetch_state_house_results(race)
        general = race.election_type == ElectionType.GENERAL
        if race.election_type not in (ElectionType.PRIMARY, ElectionType.GENERAL):
            return None

        contests = await (self._general_contests() if general else self._contests())
        matched = next((c for c in contests if c.office_type == race.office.type), None)
        if matched is None:
            return None

        total_votes = sum(choice.votes for choice in matched.choices)
        now = datetime.now(timezone.utc)
        records: list[RaceResultRecord] = []
        for choice in matched.choices:
            candidate = alaska_client.match_candidate(choice.raw_name, [c for c in race.candidates if not c.withdrawn])
            if candidate is None:
                continue
            records.append(RaceResultRecord(
                candidate_external_id=candidate.name,
                county_fips=None,
                votes=choice.votes,
                vote_pct=(choice.votes / total_votes) if total_votes else 0.0,
                pct_reporting=matched.pct_reporting,
                is_final=matched.is_certified,
                timestamp=now,
            ))
        if not records:
            return None

        # Per-district rows are a real, separately-sourced addition to the
        # statewide rows above -- a failure fetching/parsing the precinct
        # CSV (e.g. it's momentarily unavailable) never blocks the
        # statewide result, it just means no district breakdown this poll.
        try:
            precinct_rows = await (self._general_precinct_rows() if general else self._precinct_rows())
        except Exception:
            return records
        district_choices = alaska_client.district_choice_results(precinct_rows, race.office.type)
        district_pct = alaska_client.district_pct_reporting(precinct_rows, race.office.type)
        for district_number, choices in district_choices.items():
            district_total = sum(c.votes for c in choices)
            for choice in choices:
                candidate = alaska_client.match_candidate(choice.raw_name, [c for c in race.candidates if not c.withdrawn])
                if candidate is None:
                    continue
                records.append(RaceResultRecord(
                    candidate_external_id=candidate.name,
                    county_fips=district_number,  # AlaskaHouseDistrict.district_number -- see class docstring
                    votes=choice.votes,
                    vote_pct=(choice.votes / district_total) if district_total else 0.0,
                    pct_reporting=district_pct.get(district_number, matched.pct_reporting),
                    is_final=matched.is_certified,
                    timestamp=now,
                ))
        return records

    async def _fetch_state_house_results(self, race: Race) -> list[RaceResultRecord] | None:
        """Alaska's real State House races (see alaska_client.
        state_house_contests's own docstring): each district is ALREADY
        its own complete, standalone contest in the same statewide.js
        feed, so this needs none of fetch_results's own precinct-CSV
        breakdown -- county_fips is always None (this IS the finest real
        geographic unit this app tracks for these races; there's no
        sub-district breakdown to add).

        PRIMARY races read the primary feed (enr26), GENERAL races the general's own (enr/26GENR, live from 2026-11-03). The primary-only note below is why the two are never mixed: this feed is Alaska's own real 2026 PRIMARY results
        (see alaska_client's own module docstring) -- confirmed live,
        there is no real general-election data in it at all yet. A
        GENERAL race's own candidate roster is derived directly from
        these same PRIMARY results (see ingestion/
        load_ak_state_house_races.py), so without this guard a GENERAL
        race could match the SAME real primary vote rows the instant its
        roster is derived, incorrectly calling a real election that
        hasn't happened yet -- confirmed live as a real bug during this
        feature's own initial backfill, not a hypothetical concern."""
        if race.election_type not in (ElectionType.PRIMARY, ElectionType.GENERAL):
            return None
        district_number = race.office.district
        if not district_number:
            return None
        contests = await (self._state_house_general_contests() if race.election_type == ElectionType.GENERAL else self._state_house_contests())
        matched = contests.get(district_number)
        if matched is None:
            return None

        total_votes = sum(choice.votes for choice in matched.choices)
        now = datetime.now(timezone.utc)
        records: list[RaceResultRecord] = []
        for choice in matched.choices:
            candidate = alaska_client.match_candidate(choice.raw_name, [c for c in race.candidates if not c.withdrawn])
            if candidate is None:
                continue
            records.append(RaceResultRecord(
                candidate_external_id=candidate.name,
                county_fips=None,
                votes=choice.votes,
                vote_pct=(choice.votes / total_votes) if total_votes else 0.0,
                pct_reporting=matched.pct_reporting,
                is_final=matched.is_certified,
                timestamp=now,
            ))
        return records or None


class FloridaResultsProvider(ResultsProvider):
    """Live-results provider for Florida's official Election Night
    Reporting site (floridaelectionwatch.gov -- see
    app/services/florida_client.py). Florida-specific (like
    AlaskaResultsProvider/KansasResultsProvider) since it's one fixed
    state-run system for the 2026 cycle, not a shared multi-state vendor.

    Statewide AND county-level -- the same by-county table this app's
    statewide totals were already reading (via its real "Total:" row) also
    has one real row per county, so the per-county breakdown is genuine
    scraped data, never apportioned/estimated from the statewide figure.
    Same convention as ConnecticutResultsProvider/MichiganCountyResultsProvider:
    statewide rows written with county_fips=None, plus one row per matched
    county. A county name this site returns that doesn't match any FL
    County row is skipped for that county only (never guessed) -- confirmed
    live that every one of the 67 names matches this app's own County.name
    case-insensitively (the one spelling difference, this site's "Desoto"
    vs. this app's "DeSoto", is exactly what the case-insensitive match is
    for).

    Each county's own row also gets that SAME county's own real precincts-
    reporting percentage (from CountyReportingStatus, not the statewide
    voter-weighted approximation used for the statewide rows) -- a rural
    county that's fully reported and a populous one that just started
    would otherwise both show the identical, wrong blended number.

    The contest catalog (which numeric contest ID backs each office/
    district/party) requires crawling all 67 counties and is cached far
    longer than the vote totals themselves, since contest IDs are fixed
    for the whole election night while vote counts change constantly.
    """

    _CATALOG_CACHE_TTL_SECONDS = 6 * 60 * 60.0
    _RESULTS_CACHE_TTL_SECONDS = 60.0

    # FL-20 has both a regular 2026-cycle House race and a concurrent
    # special election, both primarying on the same 2026-08-18 date -- but
    # floridaelectionwatch.gov exposes exactly one "Representative in
    # Congress, District 20" contest per party, with no separate ballot
    # line for the special. Verified live 2026-08-18: that contest's own
    # scraped candidate roster (Brent Andersen, Carla Spalding, ...)
    # matches this app's HOUSE_SPECIAL race for district 20, not its
    # regular HOUSE race (whose candidate list is missing those two names
    # entirely) -- so route HOUSE_SPECIAL there and treat the regular
    # HOUSE race as genuinely uncovered by this provider, never guessed.
    _HOUSE_SPECIAL_DISTRICTS = {"20"}

    STATE_FIPS_COVERAGE = frozenset({"12"})

    def __init__(self, session_factory, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        self._catalog_cache: dict | None = None
        self._catalog_cache_at: float = 0.0
        self._reporting_cache: tuple[float, dict[str, float]] | None = None
        self._reporting_cache_at: float = 0.0
        # contest_id -> (cached_at, (statewide_choices, by_county_choices))
        self._results_cache: dict[
            str, tuple[float, tuple[list[florida_client.FloridaChoiceResult], dict[str, list[florida_client.FloridaChoiceResult]]] | None]
        ] = {}
        self._county_by_name_cache: dict[str, County] | None = None

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=20.0)
            self._owns_http_client = True
        return self._http_client

    def _county_by_name(self) -> dict[str, County]:
        if self._county_by_name_cache is None:
            db = self.session_factory()
            try:
                rows = db.query(County).options(load_only(County.fips, County.state_fips, County.name)).filter(County.state_fips == "12").all()
                self._county_by_name_cache = {c.name.strip().lower(): c for c in rows}
            finally:
                db.close()
        return self._county_by_name_cache

    async def _catalog(self) -> dict:
        now = time.monotonic()
        if self._catalog_cache is None or now - self._catalog_cache_at > self._CATALOG_CACHE_TTL_SECONDS:
            self._catalog_cache = await florida_client.discover_catalog((await self._ready_client()))
            self._catalog_cache_at = now
        return self._catalog_cache

    async def _statewide_pct_reporting(self) -> tuple[float, dict[str, float]]:
        """(statewide voter-weighted pct, {county_name: that county's own real pct})."""
        now = time.monotonic()
        if self._reporting_cache is None or now - self._reporting_cache_at > self._RESULTS_CACHE_TTL_SECONDS:
            html = await florida_client.fetch_reporting_status_html((await self._ready_client()))
            rows = florida_client.parse_reporting_status(html)
            statewide = florida_client.statewide_pct_reporting(rows)
            by_county = florida_client.pct_reporting_by_county(rows)
            self._reporting_cache = (statewide, by_county)
            self._reporting_cache_at = now
        return self._reporting_cache

    async def _contest_results(
        self, contest_id: str
    ) -> tuple[list[florida_client.FloridaChoiceResult], dict[str, list[florida_client.FloridaChoiceResult]]] | None:
        now = time.monotonic()
        cached = self._results_cache.get(contest_id)
        if cached is not None and now - cached[0] < self._RESULTS_CACHE_TTL_SECONDS:
            return cached[1]
        html = await florida_client.fetch_contest_html((await self._ready_client()), contest_id)
        statewide = florida_client.parse_contest_totals(html)
        result = (statewide, florida_client.parse_contest_by_county(html) or {}) if statewide else None
        self._results_cache[contest_id] = (now, result)
        return result

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != "12":  # Florida
            return None
        if not race.party:
            return None

        office_type = race.office.type
        if office_type == OfficeType.HOUSE and race.office.district in self._HOUSE_SPECIAL_DISTRICTS:
            return None  # this district's only real contest belongs to HOUSE_SPECIAL -- see class docstring
        lookup_type = OfficeType.HOUSE if office_type == OfficeType.HOUSE_SPECIAL else office_type
        if not florida_client.is_supported_office(lookup_type):
            return None

        catalog = await self._catalog()
        district = race.office.district if lookup_type == OfficeType.HOUSE else None
        contest = catalog.get((lookup_type, district, race.party.upper()))
        if contest is None:
            return None

        result = await self._contest_results(contest.contest_id)
        if result is None:
            return None
        choices, by_county = result

        statewide_pct_reporting, county_pct_reporting = await self._statewide_pct_reporting()
        total_votes = sum(choice.votes for choice in choices)
        now = datetime.now(timezone.utc)
        records: list[RaceResultRecord] = []
        for choice in choices:
            candidate = florida_client.match_candidate(choice.raw_name, race.candidates)
            if candidate is None:
                continue
            records.append(RaceResultRecord(
                candidate_external_id=candidate.name,
                county_fips=None,
                votes=choice.votes,
                vote_pct=(choice.votes / total_votes) if total_votes else 0.0,
                pct_reporting=statewide_pct_reporting,
                is_final=False,
                timestamp=now,
            ))
        if not records:
            return None

        county_by_name = self._county_by_name()
        for county_name, county_choices in by_county.items():
            county = county_by_name.get(county_name.strip().lower())
            if county is None:
                continue
            county_total = sum(c.votes for c in county_choices)
            county_pct = county_pct_reporting.get(county_name, statewide_pct_reporting)
            for choice in county_choices:
                candidate = florida_client.match_candidate(choice.raw_name, race.candidates)
                if candidate is None:
                    continue
                records.append(RaceResultRecord(
                    candidate_external_id=candidate.name,
                    county_fips=county.fips,
                    votes=choice.votes,
                    vote_pct=(choice.votes / county_total) if county_total else 0.0,
                    pct_reporting=county_pct,
                    is_final=False,
                    timestamp=now,
                ))
        return records


class CaliforniaResultsProvider(ResultsProvider):
    """Live-results provider for California's official CD-14 special
    election results page (see app/services/california_client.py).
    California-specific and single-race (like KansasResultsProvider) --
    this app currently only tracks the one active CA special election (the
    CD-14 general, 2026-08-18); any other California race is a real,
    disclosed gap, not something this provider guesses at.

    The page itself never publishes a real per-county breakdown table (CD-14
    is a single-county district, so there's nothing to break out) -- but it
    DOES say, in plain English, which one county the whole district sits in
    (see california_client.parse_single_county). When that's the case, the
    real district-wide total IS the real county-wide total, so results get
    attributed to that one real County row instead of a statewide/district
    county_fips=None line -- a real fact sourced from the page itself each
    fetch, never a hardcoded assumption (if CA ever adds a multi-county
    special election, parse_single_county correctly returns None for it and
    this falls back to the old district-wide-only behavior rather than
    guessing which one county a voter actually lives in).
    """

    _PAGE_CACHE_TTL_SECONDS = 60.0

    STATE_FIPS_COVERAGE = frozenset({"06"})

    def __init__(self, session_factory, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        self._results_cache: list[california_client.CaliforniaChoiceResult] | None = None
        self._single_county_cache: str | None = None
        self._results_cache_at: float = 0.0
        self._county_by_name_cache: dict[str, County] | None = None

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=15.0)
            self._owns_http_client = True
        return self._http_client

    async def _results(self) -> tuple[list[california_client.CaliforniaChoiceResult] | None, str | None]:
        now = time.monotonic()
        if self._results_cache is None or now - self._results_cache_at > self._PAGE_CACHE_TTL_SECONDS:
            resp = await (await self._ready_client()).get(california_client.RESULTS_URL, headers=california_client.HEADERS)
            resp.raise_for_status()
            self._results_cache = california_client.parse_results(resp.text)
            self._single_county_cache = california_client.parse_single_county(resp.text)
            self._results_cache_at = now
        return self._results_cache, self._single_county_cache

    def _county_by_name(self) -> dict[str, County]:
        # Same lazy, process-lifetime cache convention as
        # FloridaResultsProvider._county_by_name — California's counties
        # don't change mid-election-night, so one query is enough.
        if self._county_by_name_cache is None:
            db = self.session_factory()
            try:
                rows = db.query(County).options(load_only(County.fips, County.state_fips, County.name)).filter(County.state_fips == "06").all()
                self._county_by_name_cache = {c.name.strip().lower(): c for c in rows}
            finally:
                db.close()
        return self._county_by_name_cache

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if (
            race.office.state_fips != "06"  # California
            or race.office.type != OfficeType.HOUSE_SPECIAL
            or race.office.district != "14"
        ):
            return None

        choices, county_name = await self._results()
        if not choices:
            return None

        county_fips = None
        if county_name is not None:
            county = self._county_by_name().get(county_name.strip().lower())
            county_fips = county.fips if county is not None else None

        candidates_by_name = {c.name: c for c in race.candidates}
        total_votes = sum(choice.votes for choice in choices)
        now = datetime.now(timezone.utc)
        records: list[RaceResultRecord] = []
        for choice in choices:
            candidate = candidates_by_name.get(choice.name)
            if candidate is None:
                continue
            records.append(RaceResultRecord(
                candidate_external_id=candidate.name,
                county_fips=county_fips,
                votes=choice.votes,
                vote_pct=(choice.votes / total_votes) if total_votes else 0.0,
                pct_reporting=choice.pct_reporting,
                is_final=False,
                timestamp=now,
            ))
        return records if records else None


class WyomingResultsProvider(ResultsProvider):
    """Live-results provider for Wyoming's official election-night results
    (sos.wyo.gov -- see app/services/wyoming_client.py).

    Statewide totals come unconditionally from the single election-night
    "unofficial" summary PDF (real-time from the first count onward). That
    same PDF also carries a real, immediate per-county breakdown (confirmed
    live 2026-08-20 -- see wyoming_client._parse_county_rows's docstring),
    which is this provider's PRIMARY per-county source: all 23 real
    counties, available alongside the statewide total on election night,
    no certification wait.

    A SUPPLEMENTARY, higher-authority layer is added on top once a given
    county's own separately-published "Precinct-by-Precinct Summary" PDF
    (see wyoming_client's module docstring) is both posted (real 2024
    precedent: days-to-weeks after election night, via canvassing-board
    certification) and actually parses -- confirmed live 2026-08-20: the
    large majority of counties' 2026 PbP files (17 of 23) use a broken/
    obfuscated embedded font with no real ToUnicode mapping and simply
    never parse, which no longer blocks or degrades that county's coverage
    since the statewide-sourced rows above already cover it; whichever
    subset of counties DOES parse just gets upgraded to a real is_final=True
    row once available, same "real data or nothing, upgrade opportunistically"
    rule as every other gap in this app.
    """

    _PAGE_CACHE_TTL_SECONDS = 5 * 60.0
    _RESULTS_URL = f"{wyoming_client.BASE_URL}/Elections/Docs/2026/2026PrimaryResults.aspx"
    # Per-county PbP files are either not posted yet (retry occasionally --
    # a county's canvassing board could certify at any time) or, once
    # posted, real certified/final data that will never change -- either
    # way there's no need to re-fetch a successfully-parsed county on every
    # poll cycle, so this cache lives far longer than the statewide one.
    _COUNTY_CACHE_TTL_SECONDS = 30 * 60.0

    STATE_FIPS_COVERAGE = frozenset({"56"})

    def __init__(self, session_factory=None, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        self._results_cache: wyoming_client.WyomingResults | None = None
        self._results_cache_at: float = 0.0
        self._counties_by_name: dict[str, County] | None = None
        self._county_pbp_cache: dict[str, list[wyoming_client.WyomingCountyPartyTotals] | None] = {}
        self._county_pbp_cache_at: dict[str, float] = {}
        self._county_pbp_inflight: dict[str, asyncio.Future] = {}
        self._county_pbp_parsed: dict[bytes, list[wyoming_client.WyomingCountyPartyTotals]] = {}

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=20.0, follow_redirects=True)
            self._owns_http_client = True
        return self._http_client

    async def _results(self) -> wyoming_client.WyomingResults | None:
        now = time.monotonic()
        if self._results_cache is not None and now - self._results_cache_at <= self._PAGE_CACHE_TTL_SECONDS:
            return self._results_cache
        html = await wyoming_client.fetch_results_page_html((await self._ready_client()), self._RESULTS_URL)
        pdf_url = wyoming_client.find_statewide_summary_pdf_url(html)
        if pdf_url is None:
            self._results_cache = None
            self._results_cache_at = now
            return None
        pdf_bytes = await wyoming_client.fetch_pdf_bytes((await self._ready_client()), pdf_url)
        # pdfplumber's own text extraction is real synchronous CPU work --
        # moved off the event loop the same way massachusetts_client.py's
        # fetch_results_pdf_text is, so a slow multi-page parse doesn't
        # freeze every other in-flight request while it runs.
        self._results_cache = await asyncio.to_thread(wyoming_client.parse_statewide_summary_pdf, pdf_bytes)
        self._results_cache_at = now
        return self._results_cache

    def _counties(self) -> dict[str, County]:
        if self._counties_by_name is None:
            self._counties_by_name = {}
            if self.session_factory is not None:
                db = self.session_factory()
                try:
                    for county in db.query(County).options(load_only(County.fips, County.state_fips, County.name)).filter(County.state_fips == "56").all():
                        self._counties_by_name[county.name] = county
                finally:
                    db.close()
        return self._counties_by_name

    async def _county_party_totals(
        self, county_name: str, year: int, election_type: str
    ) -> list[wyoming_client.WyomingCountyPartyTotals] | None:
        now = time.monotonic()
        cached_at = self._county_pbp_cache_at.get(county_name, 0.0)
        if county_name in self._county_pbp_cache and now - cached_at <= self._COUNTY_CACHE_TTL_SECONDS:
            return self._county_pbp_cache[county_name]
        # Every Wyoming race walks all of the counties, and the races are polled together: without this, each of them found the cache empty and fetched + parsed the same PDF at once
        # (pdfplumber is pure-Python CPU that holds the GIL -- measured at over half of the server's CPU, stalling the event loop for seconds). One load per county is shared.
        pending = self._county_pbp_inflight.get(county_name)
        if pending is None:
            pending = asyncio.ensure_future(self._load_county_party_totals(county_name, year, election_type, now))
            self._county_pbp_inflight[county_name] = pending
            pending.add_done_callback(lambda _task, name=county_name: self._county_pbp_inflight.pop(name, None))
        return await asyncio.shield(pending)

    async def _load_county_party_totals(
        self, county_name: str, year: int, election_type: str, now: float
    ) -> list[wyoming_client.WyomingCountyPartyTotals] | None:
        try:
            pdf_bytes = await wyoming_client.fetch_county_pbp_pdf((await self._ready_client()), year, county_name, election_type)
        except httpx.HTTPError:
            # A transient network failure never clobbers a previously real,
            # successfully-parsed county result.
            return self._county_pbp_cache.get(county_name)
        if pdf_bytes is None:
            parsed = None
        else:
            # A file that has not changed since it was last read (the 17 of 23 unreadable-font files never will) is not parsed again.
            digest = hashlib.sha1(pdf_bytes).digest()
            if digest in self._county_pbp_parsed:
                parsed = self._county_pbp_parsed[digest]
            else:
                parsed = await asyncio.to_thread(wyoming_client.parse_county_pbp_pdf, pdf_bytes)
                self._county_pbp_parsed[digest] = parsed
        self._county_pbp_cache[county_name] = parsed
        self._county_pbp_cache_at[county_name] = now
        return parsed

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != "56":  # Wyoming
            return None
        if not wyoming_client.is_supported_office(race.office.type):
            return None
        if not race.party:
            return None  # every WY contest this app tracks is partisan -- see wyoming_client's module docstring

        results = await self._results()
        if results is None:
            return None  # nothing posted yet tonight -- a real, disclosed gap

        match = next(
            (
                pt for pt in results.party_totals
                if pt.office_type == race.office.type and pt.party == race.party.upper()
            ),
            None,
        )
        if match is None:
            return None

        # The PDF never names its columns (see wyoming_client's module
        # docstring) -- matched purely by real column position against this
        # app's own real candidate roster, sorted the same alphabetical-by-
        # surname way Wyoming's own ballot always does. Only trusted when
        # the two counts agree exactly; a mismatch (e.g. a withdrawn-but-
        # still-printed candidate adding an extra real column) means this
        # never guesses which column belongs to whom -- the race is simply
        # left with no live data rather than a possibly-misattributed one.
        active = sorted(
            (c for c in race.candidates if not c.withdrawn), key=lambda c: wyoming_client.surname_sort_key(c.name)
        )
        if len(active) != len(match.votes_in_ballot_order):
            return None

        total_votes = sum(match.votes_in_ballot_order)
        if total_votes <= 0:
            return None
        now = datetime.now(timezone.utc)
        records = [
            RaceResultRecord(
                candidate_external_id=candidate.name,
                county_fips=None,
                votes=votes,
                vote_pct=votes / total_votes,
                pct_reporting=match.pct_reporting,
                is_final=results.is_official,
                timestamp=now,
            )
            for candidate, votes in zip(active, match.votes_in_ballot_order)
        ]

        # PRIMARY real per-county source: the statewide summary PDF's own
        # real per-county rows (confirmed live 2026-08-20 -- see
        # wyoming_client._parse_county_rows's docstring). Available for all
        # 23 real counties immediately alongside the statewide total, not
        # gated on certification -- unlike the separate per-county PbP
        # files below, which use a broken/obfuscated embedded font on the
        # large majority of counties and aren't posted for weeks regardless.
        for county_name, county_votes in match.county_votes_in_ballot_order.items():
            county = self._counties().get(county_name)
            if county is None or len(active) != len(county_votes):
                continue
            county_total_votes = sum(county_votes)
            if county_total_votes <= 0:
                continue
            records.extend(
                RaceResultRecord(
                    candidate_external_id=candidate.name,
                    county_fips=county.fips,
                    votes=votes,
                    vote_pct=votes / county_total_votes,
                    pct_reporting=match.pct_reporting,
                    is_final=results.is_official,
                    timestamp=now,
                )
                for candidate, votes in zip(active, county_votes)
            )

        # SUPPLEMENTARY, higher-authority real per-county detail once a
        # county's own certified Precinct-by-Precinct file is posted and
        # actually parses (see class docstring) -- added AFTER the
        # statewide-sourced rows above so a real is_final=True row (this
        # county's genuine certified tally) becomes the latest, and
        # therefore authoritative, snapshot for that county once available.
        # A per-county fetch/parse gap for any individual county (not yet
        # certified, a transient fetch error, a candidate-count mismatch,
        # or -- confirmed live -- that county's file using an unreadable
        # embedded font) never blocks or alters the rows already added
        # above for it.
        #
        # Timestamped strictly after `now` (not reusing it) so this is
        # unambiguously the "latest row" whenever both sources have data
        # for the same county in the same poll -- ResultSnapshot rows with
        # identical timestamps have no defined tie-break order.
        pbp_timestamp = datetime.now(timezone.utc)
        for county_name, county in self._counties().items():
            try:
                county_totals = await self._county_party_totals(
                    county_name, race.election_date.year, race.election_type.value
                )
            except Exception:
                continue
            if not county_totals:
                continue
            county_match = next(
                (
                    pt for pt in county_totals
                    if pt.office_type == race.office.type and pt.party == race.party.upper()
                ),
                None,
            )
            if county_match is None or len(active) != len(county_match.votes_in_ballot_order):
                continue
            county_total_votes = sum(county_match.votes_in_ballot_order)
            if county_total_votes <= 0:
                continue
            # pct_reporting falls back to the same real statewide fraction
            # used for the primary row above (never a pessimistic 0.0) --
            # this file's own real text only ever distinguishes Official
            # vs Unofficial (see _is_official_page), it doesn't carry an
            # independent completeness number, and a real "Unofficial"
            # county file (confirmed live: Teton's, genuinely reporting
            # real non-final vote counts) must never make a county that
            # the statewide PDF already shows as fully reported look like
            # it regressed to 0% -- that would defeat the "latest row
            # wins" completeness check this row is about to become the
            # latest of.
            supplementary_pct_reporting = 1.0 if county_match.is_final else match.pct_reporting
            records.extend(
                RaceResultRecord(
                    candidate_external_id=candidate.name,
                    county_fips=county.fips,
                    votes=votes,
                    vote_pct=votes / county_total_votes,
                    pct_reporting=supplementary_pct_reporting,
                    is_final=county_match.is_final,
                    timestamp=pbp_timestamp,
                )
                for candidate, votes in zip(active, county_match.votes_in_ballot_order)
            )

        return records


class GeorgiaResultsProvider(ResultsProvider):
    """Live-results provider for Georgia's official results portal
    (results.sos.ga.gov -- a newer version of the same Enhanced Voting
    platform Virginia/Washington run via EnhancedVotingResultsProvider
    above; see enhanced_voting_client.py's "V2" section for the real API
    shape differences). Georgia-specific (like Kansas/Alaska/Wyoming)
    rather than config-table-driven, since it's one fixed state-run system.

    The real election id for a given Race is discovered by matching
    race.election_date against the jurisdiction's own real elections list
    (enhanced_voting_client.find_election_id), never hardcoded, so a future
    Georgia special/primary needs no code change here.
    """

    _BASE_URL = "https://results.sos.ga.gov/results/public/api"
    _JURISDICTION = "Georgia"
    _STATE_FIPS = "13"
    STATE_FIPS_COVERAGE = frozenset({_STATE_FIPS})
    _JURISDICTION_CACHE_TTL_SECONDS = 5 * 60.0

    def state_legislative_states(self) -> frozenset[str]:
        return self.STATE_FIPS_COVERAGE

    def covers_race(self, race: Race) -> bool:
        return self.covers_state(race.office.state_fips) and race.office.type in {
            OfficeType.SENATE, OfficeType.GOVERNOR, OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL,
            OfficeType.LIEUTENANT_GOVERNOR, OfficeType.ATTORNEY_GENERAL, OfficeType.SECRETARY_OF_STATE,
            OfficeType.OTHER_STATEWIDE, OfficeType.BALLOT_MEASURE, OfficeType.STATE_LEG_UPPER, OfficeType.STATE_LEG_LOWER,
        }

    def __init__(self, session_factory=None, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        self._jurisdiction_cache: dict | None = None
        self._jurisdiction_cache_at: float = 0.0
        self._county_by_name: dict[str, County] | None = None

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=15.0)
            self._owns_http_client = True
        return self._http_client

    def _counties(self) -> dict[str, County]:
        if self._county_by_name is None:
            self._county_by_name = {}
            if self.session_factory is not None:
                db = self.session_factory()
                try:
                    for county in db.query(County).options(load_only(County.fips, County.state_fips, County.name)).filter(County.state_fips == self._STATE_FIPS).all():
                        self._county_by_name[county.name.strip().lower()] = county
                finally:
                    db.close()
        return self._county_by_name

    def _resolve_county_fips(self, locality_name: str, map_feature_id: str) -> str | None:
        # Georgia's own real mapFeatureId convention is the bare county
        # name (e.g. "Clayton") -- same by-name resolution Washington's
        # EnhancedVotingResultsProvider rows already use.
        counties = self._counties()
        for raw in (map_feature_id, locality_name):
            normalized = raw.strip().lower()
            if normalized.endswith(" county"):
                normalized = normalized[: -len(" county")]
            county = counties.get(normalized)
            if county is not None:
                return county.fips
        return None

    async def _jurisdiction(self) -> dict:
        now = time.monotonic()
        if self._jurisdiction_cache is None or now - self._jurisdiction_cache_at > self._JURISDICTION_CACHE_TTL_SECONDS:
            self._jurisdiction_cache = await enhanced_voting_client.fetch_jurisdiction(
                (await self._ready_client()), self._BASE_URL, self._JURISDICTION
            )
            self._jurisdiction_cache_at = now
        return self._jurisdiction_cache

    @staticmethod
    def _jurisdiction_avg_pct_reporting(jurisdiction_data: dict) -> float | None:
        """Real, disclosed, per-county reporting-completeness average from
        the jurisdiction's own childLocalities -- a genuinely more accurate
        stand-in for a race's own pct_reporting than the contest-level
        reportingStatus.reportingUnits/totalUnits ratio each choice's own
        pct_reporting is built from (see enhanced_voting_client.
        contest_to_results). Confirmed real, live gap (2026-08-25): Georgia's
        13th congressional district special-election runoff's contest-level
        ratio is COUNTY-granular (6 counties total for the district), so it
        reads "6 of 6 reporting" (100%) the moment every county has
        submitted its very first partial update.

        Uses precinctsReporting, NOT the same-shaped childLocalities field
        percentReporting an earlier version of this fix used -- confirmed
        live 2026-08-25 that the two are genuinely different, independently-
        tracked figures on this platform, and percentReporting is the wrong
        one: it moved only from ~38% to ~46% over an hour of real, active
        counting while MSNBC's own reporting (backed by the same underlying
        county reporting, per the AP/Edison-style consortium every network
        draws from) had already reached 88%. precinctsReporting tracked
        that real pace correctly (~87% at the same moment) -- each real
        county's own reported fraction of ITS OWN real precincts, the
        actual precinct-level analogue of the "reportingUnits/totalUnits"
        concept every other state's own feed already exposes at a coarser
        grain, whereas percentReporting appears to be some other, slower-
        moving figure this platform separately tracks (its exact real
        definition was never confirmed, and given the direct MSNBC
        cross-check above, was never worth chasing further). Averaging the
        real per-county precinctsReporting fractions is the same "assume
        roughly even reporting across units" estimate already used
        everywhere else in this app (see _precinct_ratio_votes_left's
        identical caveat), just applied to Georgia's own real, finer-grained
        per-county signal instead of the coarser, misleadingly-binary
        contest-level figure. The ORIGINAL false-100% bug this whole
        correction guards against is unchanged either way: the contest-level
        reportingUnits/totalUnits fed straight into is_mathematically_
        clinched, which (correctly, given that false premise) treated zero
        votes as outstanding and called a leader "clinched" days before
        Georgia's own isOfficialResults ever went true and while real vote
        totals kept climbing between polls.
        """
        localities = jurisdiction_data.get("childLocalities") or []
        values = [loc.get("precinctsReporting") for loc in localities if loc.get("precinctsReporting") is not None]
        if not values:
            return None
        return sum(values) / len(values)

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != self._STATE_FIPS:
            return None

        jurisdiction_data = await self._jurisdiction()
        election_id = enhanced_voting_client.find_election_id(jurisdiction_data, race.election_date.isoformat())
        if election_id is None:
            return None  # no real Georgia election configured for this date yet

        from app.services import georgia_results
        # A same-day recount applies only to the contest actually recounted,
        # not every office that shared the original ballot.
        for event in jurisdiction_data.get('elections') or []:
            recount_id=event.get('publicElectionId','')
            if event.get('electionDate')!=race.election_date.isoformat() or 'recount' not in recount_id.lower():
                continue
            try:
                recount=await enhanced_voting_client.fetch_election_data(
                    await self._ready_client(),self._BASE_URL,self._JURISDICTION,recount_id)
            except (httpx.HTTPError,ValueError):
                continue
            metadata=recount.get('election') or {}
            if metadata.get('isOfficialResults') is True and metadata.get('isProduction') is True and str(metadata.get('electionDate'))[:10]==race.election_date.isoformat() and georgia_results.match_contest(recount.get('ballotItems') or [],race) is not None:
                election_id=recount_id
                break

        if race.election_type == ElectionType.GENERAL:
            try:
                if getattr(race,'is_special',False) or race.office.type==OfficeType.HOUSE_SPECIAL:
                    metadata=await enhanced_voting_client._cached_request((await self._ready_client()),f'{self._BASE_URL}/elections/{self._JURISDICTION}/{election_id}')
                    title=enhanced_voting_client._english_text(metadata.get('name'))
                    if metadata.get('isProduction') is not True or str(metadata.get('electionDate'))[:10]!=race.election_date.isoformat() or not re.search(r'\bspecial\b',title,re.I) or re.search(r'\b(primary|test|demo|mock)\b',title,re.I):
                        return None
                else:
                    await enhanced_voting_client.verify_general_election((await self._ready_client()), f"{self._BASE_URL}/elections/{self._JURISDICTION}", election_id, race.election_date.isoformat())
            except (httpx.HTTPError, ValueError):
                return None

        data = await enhanced_voting_client.fetch_election_data(
            (await self._ready_client()), self._BASE_URL, self._JURISDICTION, election_id
        )
        contests = data.get("ballotItems") or []
        # HOUSE_SPECIAL races (e.g. GA-13's 2026 special) share the exact
        # same real "US House of Representatives - District N" contest
        # naming HOUSE races use -- match_contest's keyword table only
        # keys off plain HOUSE (shared with VA/WA, which have no specials
        # on this platform), so look it up the same way FloridaResultsProvider
        # already does for HOUSE_SPECIAL.
        matched = georgia_results.match_contest(contests, race)
        if matched is None:
            return None

        # Georgia's real candidate names carry a "(Party)" suffix and
        # sometimes a quoted nickname this app's own stored names don't
        # (see clean_georgia_candidate_name) -- matched on the cleaned
        # name, but the DB's own exact name is always what gets emitted
        # (see every other *ResultsProvider's candidate_external_id
        # convention).
        bindings = georgia_results.bind_candidates(matched, race.candidates)
        if not bindings:
            return None  # a partial roster must never change the denominator
        db_by_clean_name = {georgia_results.key(name): candidate for name,candidate in bindings.items()}

        is_final = (data.get("election") or {}).get("isOfficialResults") is True
        # Prefer the real, more granular jurisdiction-level average over each
        # choice's own contest-level ratio -- see
        # _jurisdiction_avg_pct_reporting's own docstring for the exact,
        # confirmed-live regression this fixes (a false 100%/math-clinch for
        # GA-13's 2026 special-election runoff). None only when Georgia's
        # own childLocalities data isn't usable for some reason, in which
        # case each choice's own (coarser, but still real) figure is used
        # as before rather than leaving pct_reporting unset entirely.
        corrected_pct_reporting = self._jurisdiction_avg_pct_reporting(jurisdiction_data)
        if is_final:
            corrected_pct_reporting = 1.0
        now = datetime.now(timezone.utc)
        source_time = (data.get('election') or {}).get('asOf')
        try:
            published = datetime.fromisoformat(source_time.replace('Z','+00:00')) if isinstance(source_time,str) else None
        except ValueError:
            published = None
        records: list[RaceResultRecord] = []
        for choice in enhanced_voting_client.contest_to_results(matched):
            candidate = db_by_clean_name.get(georgia_results.key(choice.name))
            if candidate is None:
                continue  # a real candidate name this app can't match to a Candidate row -- never guessed
            records.append(RaceResultRecord(
                candidate_external_id=candidate.name, county_fips=None, votes=choice.votes,
                vote_pct=choice.vote_pct,
                pct_reporting=corrected_pct_reporting if corrected_pct_reporting is not None else choice.pct_reporting,
                is_final=is_final, timestamp=now,
                candidate_id=candidate.id, source_published_at=published,
                source_provider='GeorgiaResultsProvider',
                reporting_basis=REPORTING_BASIS_PRECINCTS if is_final else REPORTING_BASIS_SOURCE_PROGRESS,
            ))
        if not records:
            return None
        projected = georgia_results.projection_candidate(race,records)
        if projected is not None:
            records=[replace(row,network_call=row.candidate_id==projected) for row in records]

        # Additive real per-county detail -- a breakdown fetch/resolution
        # failure never blocks the statewide result above (same precedent
        # as AlaskaResultsProvider/EnhancedVotingResultsProvider).
        try:
            breakdown = await enhanced_voting_client.fetch_ballot_item_breakdown(
                (await self._ready_client()), self._BASE_URL, self._JURISDICTION, election_id, matched["id"],
            )
        except httpx.HTTPError:
            breakdown = None

        if breakdown is not None:
            for locality in enhanced_voting_client.breakdown_to_localities(breakdown):
                county_fips = self._resolve_county_fips(locality.locality_name, locality.map_feature_id)
                if county_fips is None:
                    continue  # a real locality name this app can't match to a County row -- never guessed
                if not locality.choices or len(locality.choices)!=len(bindings) or any(georgia_results.key(choice.name) not in db_by_clean_name for choice in locality.choices):
                    continue  # withhold an incomplete local roster as a whole
                for choice in locality.choices:
                    candidate = db_by_clean_name.get(georgia_results.key(choice.name))
                    if candidate is None:
                        continue
                    records.append(RaceResultRecord(
                        candidate_external_id=candidate.name, county_fips=county_fips, votes=choice.votes,
                        vote_pct=choice.vote_pct, pct_reporting=choice.pct_reporting, is_final=is_final,
                        timestamp=now,
                        candidate_id=candidate.id, source_published_at=published,
                        source_provider='GeorgiaResultsProvider',
                        reporting_basis=REPORTING_BASIS_PRECINCTS,
                    ))

        return records


class OklahomaResultsProvider(ResultsProvider):
    """Live-results provider for Oklahoma's official results portal
    (results.okelections.gov -- see app/services/oklahoma_client.py).

    Unlike Wyoming's delayed-canvassing county files, Oklahoma's real
    per-county detail comes from the SAME real source, on the same real
    timeline, as its statewide numbers: the site's own CW/{countyCode}
    endpoint returns the identical real races, just scoped to one county.
    Building a full per-county picture means one CW call per real Oklahoma
    county (77) -- fetched ONCE per election date and shared across every
    OK race polled that cycle (an asyncio.Lock guards the fetch so
    concurrently-polled races don't each independently trigger their own
    77-call fetch), not repeated per race.
    """

    _TOKEN_TTL_SECONDS = 20 * 60.0  # real login endpoint's JWT is longer-lived; re-login well before any doubt
    _RESULTS_CACHE_TTL_SECONDS = 60.0
    _STATE_FIPS = "40"
    STATE_FIPS_COVERAGE = frozenset({_STATE_FIPS})

    def __init__(self, session_factory=None, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        self._token: str | None = None
        self._token_at: float = 0.0
        self._token_lock = asyncio.Lock()
        # electionDate string (YYYYMMDD) -> real parsed data for that date.
        self._results_cache: dict[str, dict | None] = {}
        self._results_cache_at: dict[str, float] = {}
        self._results_locks: dict[str, asyncio.Lock] = {}
        self._counties_by_fips_name: dict[str, County] | None = None

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=15.0)
            self._owns_http_client = True
        return self._http_client

    def _counties(self) -> dict[str, County]:
        # Keyed by both the real county name and a space-stripped variant --
        # Oklahoma's own portal renders some real multi-word county names
        # without spaces (confirmed live: "LeFlore" for the real "Le Flore"
        # County this app's own Census-sourced County table uses), and
        # rather than special-case that one county this normalizes both
        # sides the same way any *_client.py name-match already does.
        if self._counties_by_fips_name is None:
            self._counties_by_fips_name = {}
            if self.session_factory is not None:
                db = self.session_factory()
                try:
                    for county in db.query(County).options(load_only(County.fips, County.state_fips, County.name)).filter(County.state_fips == self._STATE_FIPS).all():
                        key = county.name.strip().lower()
                        self._counties_by_fips_name[key] = county
                        self._counties_by_fips_name[key.replace(" ", "")] = county
                finally:
                    db.close()
        return self._counties_by_fips_name

    async def _token_for_requests(self) -> str:
        now = time.monotonic()
        async with self._token_lock:
            if self._token is None or now - self._token_at > self._TOKEN_TTL_SECONDS:
                resp = await (await self._ready_client()).put(
                    oklahoma_client.BASE_URL + "enrapi/login/",
                    json=oklahoma_client.login_payload(), headers=oklahoma_client.HEADERS,
                )
                resp.raise_for_status()
                self._token = oklahoma_client.parse_login_token(resp.text)
                self._token_at = now
            return self._token

    async def _get(self, path: str) -> httpx.Response:
        token = await self._token_for_requests()
        auth_headers = dict(oklahoma_client.HEADERS, Authorization=f"Bearer {token}")
        resp = await (await self._ready_client()).get(oklahoma_client.BASE_URL + path, headers=auth_headers)
        if resp.status_code == 401:
            # Real token expiry/invalidation -- force one real re-login and retry once.
            async with self._token_lock:
                self._token = None
            token = await self._token_for_requests()
            auth_headers = dict(oklahoma_client.HEADERS, Authorization=f"Bearer {token}")
            resp = await (await self._ready_client()).get(oklahoma_client.BASE_URL + path, headers=auth_headers)
        resp.raise_for_status()
        return resp

    async def _fetch_all(self, election_date: str) -> dict | None:
        """Real statewide + real per-county races/results for this one
        election date, fetched fresh. None when this date isn't configured
        yet or its results aren't posted (a real, disclosed "not ready"
        gap -- see oklahoma_client's module docstring), never fabricated."""
        config_resp = await self._get(f"enrapi/getconfig/{election_date}")
        config = config_resp.json()
        if not config.get("elecValid") or not config.get("haveSWElec"):
            return None

        sw_resp = await self._get(f"enrapi/getelec/{election_date}/SW/xx")
        sw_data = sw_resp.json()
        statewide = oklahoma_client.parse_races_and_results(sw_data)
        if not statewide:
            return None  # real "not ready for publication yet" case

        counties: dict[str, list] = {}
        if config.get("haveCWElec"):
            counties_by_name = self._counties()
            for code, name in oklahoma_client.county_codes(config).items():
                county = counties_by_name.get(name.strip().lower())
                if county is None:
                    continue  # a real county name this app can't match to a County row -- never guessed
                try:
                    cw_resp = await self._get(f"enrapi/getelec/{election_date}/CW/{code}")
                except httpx.HTTPError:
                    continue
                cw_data = cw_resp.json()
                counties[county.fips] = oklahoma_client.parse_races_and_results(cw_data)

        return {"is_official": bool(sw_data.get("isOfficial")), "statewide": statewide, "counties": counties}

    async def _results(self, election_date: str) -> dict | None:
        now = time.monotonic()
        cached_at = self._results_cache_at.get(election_date, 0.0)
        if election_date in self._results_cache and now - cached_at <= self._RESULTS_CACHE_TTL_SECONDS:
            return self._results_cache[election_date]

        lock = self._results_locks.setdefault(election_date, asyncio.Lock())
        async with lock:
            # Another concurrently-polled OK race may have already refreshed
            # this while we were waiting on the lock.
            now = time.monotonic()
            cached_at = self._results_cache_at.get(election_date, 0.0)
            if election_date in self._results_cache and now - cached_at <= self._RESULTS_CACHE_TTL_SECONDS:
                return self._results_cache[election_date]

            data = await self._fetch_all(election_date)
            self._results_cache[election_date] = data
            self._results_cache_at[election_date] = now
            return data

    def _records_for(
        self, race: Race, matched: oklahoma_client.OklahomaRace, result: oklahoma_client.OklahomaRaceResult,
        county_fips: str | None, is_final: bool, now: datetime,
    ) -> list[RaceResultRecord]:
        db_names = [c.name for c in race.candidates]
        name_map = oklahoma_client.match_candidate_names(matched.candidates, db_names)
        if not name_map:
            return []
        total_votes = sum(result.cand_votes)
        return [
            RaceResultRecord(
                candidate_external_id=name_map[api_name],
                county_fips=county_fips,
                votes=votes,
                vote_pct=(votes / total_votes) if total_votes else 0.0,
                pct_reporting=result.reporting_percent,
                is_final=is_final,
                timestamp=now,
            )
            for api_name, votes in zip(matched.candidates, result.cand_votes)
            if api_name in name_map
        ]

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != self._STATE_FIPS:
            return None
        if not oklahoma_client.is_supported_office(race.office.type):
            return None
        # Every partisan OK contest this app tracks has a party -- a ballot
        # measure genuinely doesn't (see ingestion/load_ballot_measures.py),
        # matched by its own state-question number instead (see
        # oklahoma_client.match_race's own BALLOT_MEASURE branch).
        if race.election_type != ElectionType.GENERAL and not race.party and race.office.type != OfficeType.BALLOT_MEASURE:
            return None

        election_date = race.election_date.strftime("%Y%m%d")
        data = await self._results(election_date)
        if data is None:
            return None

        statewide_races = [r for r, _ in data["statewide"]]
        matched = oklahoma_client.match_race(statewide_races, race.office.type, race.party, race.office.district)
        if matched is None:
            return None
        sw_result = next((res for r, res in data["statewide"] if r.race_id == matched.race_id), None)
        if sw_result is None:
            return None

        # The statewide record's own real certification flag is the one
        # this provider trusts for both statewide and per-county rows below
        # (see class docstring: same real source/timeline for both, unlike
        # Wyoming's separately-certified county files).
        is_final = bool(data["is_official"])
        now = datetime.now(timezone.utc)
        records = self._records_for(race, matched, sw_result, None, is_final, now)
        if not records:
            return None

        for county_fips, county_pairs in data["counties"].items():
            county_result = next((res for r, res in county_pairs if r.race_id == matched.race_id), None)
            if county_result is None:
                continue
            records.extend(self._records_for(race, matched, county_result, county_fips, is_final, now))

        return records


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

    STATE_FIPS_COVERAGE = frozenset({"26"})

    def __init__(self, session_factory, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        self._config_cache: list[tuple[ClarityCountyElection, str]] = []
        self._config_cache_at: float = 0.0
        self._config_refresh_lock = threading.Lock()

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=10.0)
            self._owns_http_client = True
        return self._http_client

    def _configs(self) -> list[tuple[ClarityCountyElection, str]]:
        with self._config_refresh_lock:
            now = time.monotonic()
            if now - self._config_cache_at > self._CONFIG_CACHE_TTL_SECONDS:
                db = self.session_factory()
                try:
                    rows = (
                        db.query(ClarityCountyElection)
                        .options(joinedload(ClarityCountyElection.county).load_only(County.fips, County.state_fips, County.name))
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

        configs = await asyncio.to_thread(self._configs)
        if not configs:
            return None

        now = datetime.now(timezone.utc)
        records: list[RaceResultRecord] = []
        any_matched = False
        for config, county_name in configs:
            try:
                contests = await clarity_client.fetch_county_summary(
                    (await self._ready_client()), "MI", _clarity_county_url_segment(county_name),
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
            # A per-county Clarity account with 0 precincts reporting is not
            # "genuinely 0 votes so far" -- it means this account has since
            # moved past the election we configured it for (Clarity reuses
            # a county's site/election_id across election cycles) and is now
            # showing an empty shell for whatever's next. Verified live:
            # Macomb/Genesee/Ottawa's Aug 4 primary contests all read back
            # PR=0/V=[0,...] days after real, near-100%-reporting results had
            # already been fetched -- treating that as a real result would
            # bury correct data under fabricated zeros every poll cycle.
            if not (contest.get("PR") or 0):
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


class ConnecticutResultsProvider(ResultsProvider):
    """Live-results provider for Connecticut's official Election Night
    Reporting system (ctemspublic.pcctg.net — see app/services/
    connecticut_client.py). Connecticut-specific (like KansasResultsProvider)
    since it's one fixed, state-run system, not a shared multi-state vendor.

    Statewide AND town-level (see connecticut_client.town_results) — every
    town result is written as a county_fips row, same convention as
    MichiganCountyResultsProvider. Known, disclosed gap: this feed does not
    include every real primary CT held (confirmed live: the 3rd
    Congressional District Republican primary is absent from it) — those
    races just return None here, same as everywhere else in this app that
    has no real source for a given race.
    """

    _CACHE_TTL_SECONDS = 60.0

    STATE_FIPS_COVERAGE = frozenset({"09"})

    def __init__(self, session_factory, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        self._elections_cache: list[dict] | None = None
        self._elections_cache_at: float = 0.0
        # election_id -> (cached_at, version, lookup, state_votes, town_votes, office_precincts)
        self._election_data_cache: dict[str, tuple[float, int, dict, dict, dict, dict]] = {}
        self._county_by_name_cache: dict[str, County] | None = None

    def _client(self) -> httpx.AsyncClient:
        # ctemspublic.pcctg.net 301-redirects to a different backing domain
        # (tgstg.net) -- confirmed live, a vendor-side CNAME/rebrand, not
        # something to hardcode around since it could change again.
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=15.0, follow_redirects=True)
            self._owns_http_client = True
        return self._http_client

    async def _elections(self) -> list[dict]:
        now = time.monotonic()
        if self._elections_cache is None or now - self._elections_cache_at > self._CACHE_TTL_SECONDS:
            self._elections_cache = await connecticut_client.fetch_elections((await self._ready_client()))
            self._elections_cache_at = now
        return self._elections_cache

    async def _election_data(self, election_id: str) -> tuple[dict, dict, dict, dict]:
        now = time.monotonic()
        cached = self._election_data_cache.get(election_id)
        client = (await self._ready_client())
        version = await connecticut_client.fetch_version(client, election_id)
        if cached is not None and now - cached[0] < self._CACHE_TTL_SECONDS and cached[1] == version:
            return cached[2], cached[3], cached[4], cached[5]

        lookup = await connecticut_client.fetch_json(client, election_id, version, "Lookupdata.json")
        state_votes = await connecticut_client.fetch_json(client, election_id, version, "stateVotes_Electiondata.json")
        town_votes = await connecticut_client.fetch_json(client, election_id, version, "townVotes_Electiondata.json")
        office_precincts = await connecticut_client.fetch_json(client, election_id, version, "officePrecincts_Electiondata.json")
        self._election_data_cache[election_id] = (now, version, lookup, state_votes, town_votes, office_precincts)
        return lookup, state_votes, town_votes, office_precincts

    def _county_by_name(self) -> dict[str, County]:
        if self._county_by_name_cache is None:
            db = self.session_factory()
            try:
                rows = db.query(County).options(load_only(County.fips, County.state_fips, County.name)).filter(County.state_fips == "09").all()
                self._county_by_name_cache = {c.name.strip().lower(): c for c in rows}
            finally:
                db.close()
        return self._county_by_name_cache

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != "09":  # Connecticut
            return None

        elections = await self._elections()
        election_id = connecticut_client.find_election_id(elections, race.party, race.election_date.isoformat())
        if election_id is None:
            return None

        lookup, state_votes, town_votes, office_precincts = await self._election_data(election_id)
        office_id = connecticut_client.match_office(lookup["officeList"], race.office.type, race.office.district)
        if office_id is None:
            return None

        candidate_ids = lookup["candidateIds"]
        now = datetime.now(timezone.utc)
        records: list[RaceResultRecord] = []

        for choice in connecticut_client.statewide_results(state_votes, office_precincts, candidate_ids, office_id):
            records.append(RaceResultRecord(
                candidate_external_id=choice.name, county_fips=None, votes=choice.votes,
                vote_pct=choice.vote_pct, pct_reporting=choice.pct_reporting, is_final=False, timestamp=now,
            ))

        if not records:
            return None

        county_by_name = self._county_by_name()
        for town_name, choices in connecticut_client.town_results(town_votes, lookup["townIds"], candidate_ids, office_id).items():
            county = county_by_name.get(town_name.strip().lower())
            if county is None:
                continue
            for choice in choices:
                records.append(RaceResultRecord(
                    candidate_external_id=choice.name, county_fips=county.fips, votes=choice.votes,
                    vote_pct=choice.vote_pct, pct_reporting=choice.pct_reporting, is_final=False, timestamp=now,
                ))

        return records


class RhodeIslandV2ResultsProvider(ResultsProvider):
    """Live-results provider for Rhode Island's REAL official results system
    -- electionresults.ri.gov, the same "Enhanced Voting" election-night-
    reporting platform this app already supports for Georgia (see
    GeorgiaResultsProvider above and enhanced_voting_client.py's own "V2"
    section). Confirmed live 2026-09-11: RhodeIslandResultsProvider's own
    rigov.s3.amazonaws.com feed never posted anything at all, 2 full days
    past the real Sept 9 2026 primary (still a real, live AccessDenied on
    every key) -- ri.gov's own results index page hadn't even linked the
    2026 primary yet -- while electionresults.ri.gov had real, complete
    (39-of-39-town) results for every office this app tracks the whole
    time, just under a completely different, undocumented domain. Kept as
    its own class (not folded into GeorgiaResultsProvider) since Rhode
    Island's real contest-naming convention genuinely differs: each
    party's primary is its own separate real ballot item ("DEM Governor",
    "REP Governor"), not one combined contest the way Georgia's are, so
    matching has to filter by party BEFORE handing candidate contests to
    enhanced_voting_client.match_contest's office/district keyword logic,
    or an ambiguous 2-contest match (one per party) would resolve nothing.

    Real per-town breakdown comes from the exact same platform, for free
    (see class docstring precedent set by GeorgiaResultsProvider) --
    Rhode Island's own real mapFeatureId convention is the plain, exact
    town name (e.g. "Barrington"), matched directly against this app's own
    County.name rows (Rhode Island has no counties for election purposes;
    every County row here is a real town, same TOWN_LEVEL_STATE_FIPS
    convention as Connecticut/Massachusetts/etc).

    Candidate names carry real middle names/initials this app's own
    shorter stored names don't ("Helena Buonanno Foulkes" vs. this app's
    "Helena Foulkes") plus a real trailing "*" incumbent marker -- reuses
    rhode_island_client.match_candidate's existing surname-based matching
    (built for the OLD S3 feed's real name convention, which turns out to
    be the same real shape this platform's own names have) rather than
    duplicating that logic here.

    Placed BEFORE RhodeIslandResultsProvider and NbcRhodeIslandFallback
    ResultsProvider in get_results_provider's own list -- CompositeResults
    Provider's first-non-None-wins dispatch means neither of those is ever
    reached again for a race this one already covers, but both stay as
    real fallbacks (RhodeIslandResultsProvider in case ri.gov's own S3
    feed is ever actually used for something this platform doesn't cover;
    the NBC one in case this platform itself ever goes down).
    """

    _BASE_URL = "https://electionresults.ri.gov/results/public/api"
    _JURISDICTION = "RhodeIsland"
    _STATE_FIPS = "44"
    STATE_FIPS_COVERAGE = frozenset({_STATE_FIPS})
    _JURISDICTION_CACHE_TTL_SECONDS = 5 * 60.0

    def __init__(self, session_factory=None, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        self._jurisdiction_cache: dict | None = None
        self._jurisdiction_cache_at: float = 0.0
        self._towns_by_name: dict[str, County] | None = None

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=15.0)
            self._owns_http_client = True
        return self._http_client

    def _towns(self) -> dict[str, County]:
        if self._towns_by_name is None:
            self._towns_by_name = {}
            if self.session_factory is not None:
                db = self.session_factory()
                try:
                    for county in db.query(County).options(load_only(County.fips, County.state_fips, County.name)).filter(County.state_fips == self._STATE_FIPS).all():
                        self._towns_by_name[county.name.strip().lower()] = county
                finally:
                    db.close()
        return self._towns_by_name

    async def _jurisdiction(self) -> dict:
        now = time.monotonic()
        if self._jurisdiction_cache is None or now - self._jurisdiction_cache_at > self._JURISDICTION_CACHE_TTL_SECONDS:
            self._jurisdiction_cache = await enhanced_voting_client.fetch_jurisdiction(
                (await self._ready_client()), self._BASE_URL, self._JURISDICTION
            )
            self._jurisdiction_cache_at = now
        return self._jurisdiction_cache

    @staticmethod
    def _contest_text(contest: dict) -> str:
        for entry in contest.get("name") or []:
            if entry.get("languageId") == "en":
                return entry.get("text") or ""
        return ""

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != self._STATE_FIPS:
            return None
        if not race.party and race.election_type != ElectionType.GENERAL:
            return None  # every RI contest tracked here is partisan

        jurisdiction_data = await self._jurisdiction()
        election_id = enhanced_voting_client.find_election_id(jurisdiction_data, race.election_date.isoformat())
        if election_id is None:
            return None  # no real RI election configured for this date yet

        if race.election_type == ElectionType.GENERAL:
            try:
                await enhanced_voting_client.verify_general_election((await self._ready_client()), f"{self._BASE_URL}/elections/{self._JURISDICTION}", election_id, race.election_date.isoformat())
            except (httpx.HTTPError, ValueError):
                return None

        data = await enhanced_voting_client.fetch_election_data(
            (await self._ready_client()), self._BASE_URL, self._JURISDICTION, election_id
        )
        contests = data.get("ballotItems") or []
        # Real party-prefixed contest names ("DEM Governor"/"REP Governor")
        # -- filtered to this race's own party FIRST, so match_contest's
        # own office/district keyword logic only ever sees one real
        # candidate contest per office, never an ambiguous 2-contest match
        # (one per party) it would otherwise refuse to resolve.
        party_prefix = f"{race.party.upper()} " if race.party else None
        party_contests = [c for c in contests if self._contest_text(c).upper().startswith(party_prefix)] if party_prefix else contests
        matched = enhanced_voting_client.match_contest(party_contests, race.office.type, race.office.district)
        if matched is None:
            return None

        active = [c for c in race.candidates if not c.withdrawn]
        is_final = bool((data.get("election") or {}).get("isOfficialResults"))
        now = datetime.now(timezone.utc)
        records: list[RaceResultRecord] = []
        for choice in enhanced_voting_client.contest_to_results(matched):
            candidate = rhode_island_client.match_candidate(choice.name, active)
            if candidate is None:
                continue
            records.append(RaceResultRecord(
                candidate_external_id=candidate.name, county_fips=None, votes=choice.votes,
                vote_pct=choice.vote_pct, pct_reporting=choice.pct_reporting, is_final=is_final, timestamp=now,
            ))
        if not records:
            return None

        # Additive real per-town detail -- a breakdown fetch/resolution
        # failure never blocks the statewide result above (same precedent
        # as GeorgiaResultsProvider/AlaskaResultsProvider).
        try:
            breakdown = await enhanced_voting_client.fetch_ballot_item_breakdown(
                (await self._ready_client()), self._BASE_URL, self._JURISDICTION, election_id, matched["id"],
            )
        except httpx.HTTPError:
            breakdown = None

        if breakdown is not None:
            towns = self._towns()
            for locality in enhanced_voting_client.breakdown_to_localities(breakdown):
                town = towns.get(locality.map_feature_id.strip().lower()) or towns.get(locality.locality_name.strip().lower())
                if town is None:
                    continue  # a real locality name this app can't match to a County row -- never guessed
                for choice in locality.choices:
                    candidate = rhode_island_client.match_candidate(choice.name, active)
                    if candidate is None:
                        continue
                    records.append(RaceResultRecord(
                        candidate_external_id=candidate.name, county_fips=town.fips, votes=choice.votes,
                        vote_pct=choice.vote_pct, pct_reporting=choice.pct_reporting, is_final=is_final,
                        timestamp=now,
                    ))

        return records


class RhodeIslandResultsProvider(ResultsProvider):
    """Live-results provider for Rhode Island's official results system
    (ri.gov, backed by rigov.s3.amazonaws.com — see app/services/
    rhode_island_client.py). Rhode Island has no counties for election
    purposes; every real per-jurisdiction row here is a real town, same
    convention as ConnecticutResultsProvider/California's town rows.

    Scoped to the 2026 statewide primary only (this app's standing rule:
    only PRIMARY/special/runoff scrapers are built, never GENERAL). A real
    404/403 (RI's S3 bucket returns 403 AccessDenied for an unposted key,
    not 404 — see rhode_island_client's module docstring) before election
    night means "not posted yet", never fabricated.
    """

    _CACHE_TTL_SECONDS = 60.0
    _YEAR = 2026
    _ELECTION_TYPE = "statewide_primary"

    STATE_FIPS_COVERAGE = frozenset({"44"})

    def __init__(self, session_factory, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        self._statewide_cache: list | None = None
        self._statewide_cache_at: float = 0.0
        self._town_cache: dict[str, tuple[float, list | None]] = {}
        self._towns_by_slug: dict[str, County] | None = None

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=15.0)
            self._owns_http_client = True
        return self._http_client

    def _towns(self) -> dict[str, County]:
        if self._towns_by_slug is None:
            self._towns_by_slug = {}
            if self.session_factory is not None:
                db = self.session_factory()
                try:
                    for county in db.query(County).options(load_only(County.fips, County.state_fips, County.name)).filter(County.state_fips == "44").all():
                        self._towns_by_slug[rhode_island_client.town_slug(county.name)] = county
                finally:
                    db.close()
        return self._towns_by_slug

    async def _statewide(self) -> list | None:
        now = time.monotonic()
        if self._statewide_cache is None or now - self._statewide_cache_at > self._CACHE_TTL_SECONDS:
            data = await rhode_island_client.fetch_results_json(
                (await self._ready_client()), self._YEAR, self._ELECTION_TYPE, "statewide"
            )
            self._statewide_cache = rhode_island_client.contests_for_office(data) if data else None
            self._statewide_cache_at = now
        return self._statewide_cache

    async def _town_contests(self, slug: str) -> list | None:
        now = time.monotonic()
        cached = self._town_cache.get(slug)
        if cached is not None and now - cached[0] <= self._CACHE_TTL_SECONDS:
            return cached[1]
        data = await rhode_island_client.fetch_results_json((await self._ready_client()), self._YEAR, self._ELECTION_TYPE, slug)
        contests = rhode_island_client.contests_for_office(data) if data else None
        self._town_cache[slug] = (now, contests)
        return contests

    @staticmethod
    def _match(contests: list, race: Race):
        # race.office.district is stored zero-padded (e.g. "01"); RI's own
        # contest-name district (see rhode_island_client._parse_contest_name)
        # is a bare digit string (e.g. "1") -- strip padding on both sides
        # before comparing, same convention as connecticut_client.match_office.
        target_district = (race.office.district or "").lstrip("0") or None
        return next(
            (
                c for c in contests
                if c.office_type == race.office.type and c.party == race.party.upper()
                and ((c.district or "").lstrip("0") or None) == target_district
            ),
            None,
        )

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != "44":  # Rhode Island
            return None
        if not rhode_island_client.is_supported_office(race.office.type):
            return None
        if not race.party:
            return None  # every RI contest this app tracks here is partisan

        statewide_contests = await self._statewide()
        if statewide_contests is None:
            return None  # not posted yet -- a real, disclosed gap
        match = self._match(statewide_contests, race)
        if match is None:
            return None

        active = [c for c in race.candidates if not c.withdrawn]
        now = datetime.now(timezone.utc)
        records: list[RaceResultRecord] = []

        total_votes = sum(choice.votes for choice in match.choices)
        if total_votes <= 0:
            return None
        for choice in match.choices:
            candidate = rhode_island_client.match_candidate(choice.raw_name, active)
            if candidate is None:
                continue
            records.append(RaceResultRecord(
                candidate_external_id=candidate.name, county_fips=None, votes=choice.votes,
                vote_pct=choice.votes / total_votes, pct_reporting=match.pct_reporting,
                is_final=False, timestamp=now,
            ))
        if not records:
            return None

        # Real per-town detail: RI's own town-level results files are
        # posted alongside the statewide roll-up on election night itself
        # (no separate certification wait, unlike Wyoming's county PbP
        # files) -- see rhode_island_client's module docstring.
        for slug, county in self._towns().items():
            town_contests = await self._town_contests(slug)
            if not town_contests:
                continue
            town_match = self._match(town_contests, race)
            if town_match is None:
                continue
            town_total_votes = sum(choice.votes for choice in town_match.choices)
            if town_total_votes <= 0:
                continue
            for choice in town_match.choices:
                candidate = rhode_island_client.match_candidate(choice.raw_name, active)
                if candidate is None:
                    continue
                records.append(RaceResultRecord(
                    candidate_external_id=candidate.name, county_fips=county.fips, votes=choice.votes,
                    vote_pct=choice.votes / town_total_votes, pct_reporting=town_match.pct_reporting,
                    is_final=False, timestamp=now,
                ))

        return records


_NBC_PARTY_CODE = {"REP": "gop", "DEM": "dem"}


class NbcRhodeIslandFallbackResultsProvider(ResultsProvider):
    """Temporary stand-in for Rhode Island's own official results feed (see
    RhodeIslandResultsProvider above), which has posted nothing at all for
    the real 2026 primary well past when it should have -- confirmed live
    2026-09-10 (the morning after the real Sept 9 primary): rigov.s3.
    amazonaws.com still returns a real AccessDenied for every race, and
    ri.gov's own results index page hasn't even linked to the 2026 primary
    yet. User-directed exception (2026-09-10) to read NBC's own real, live
    vote counts here in the meantime.

    Placed immediately after RhodeIslandResultsProvider in
    get_results_provider's own list -- CompositeResultsProvider's first-
    non-None-wins dispatch means this is automatically never reached again,
    for a given race, the moment RI's own official feed starts actually
    returning real data for it. Nothing to manually swap back later.

    Reads only NBC's own real per-candidate `votes` and `percentIn` here,
    never its editorial callStatus/isWinner (same restriction
    nbc_call_service.py already holds itself to elsewhere in this app) --
    this app's own race_calling_service decides when a race is actually
    called, from these real vote counts, never from NBC's own judgment.

    Statewide only: NBC's own Rhode Island page carries no real per-town
    breakdown the way its New Hampshire one does -- a real, disclosed gap,
    not a shortcut. is_final is always False here for the same reason this
    is temporary at all: a real official certification is what should
    eventually supersede this, not this provider's own guess about when
    Rhode Island's count is done.
    """

    STATE_FIPS_COVERAGE = frozenset({"44"})

    def __init__(self):
        pass

    @staticmethod
    def _percent_in_fraction(summary: dict) -> float:
        value = summary.get("percentIn")
        return (value / 100.0) if isinstance(value, (int, float)) else 0.0

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != "44":  # Rhode Island
            return None
        if not nbc_client.is_supported_office(race.office.type):
            return None
        if not race.party:
            return None  # every RI primary tracked here is partisan
        nbc_party = _NBC_PARTY_CODE.get(race.party.upper())
        if nbc_party is None:
            return None

        url = nbc_client.race_url("Rhode Island", race.office.type, race.election_type)
        if url is None:
            return None
        try:
            data = await asyncio.to_thread(nbc_client.fetch_race_json, url)
        except httpx.HTTPError:
            return None
        if data is None:
            return None

        active = [c for c in race.candidates if not c.withdrawn]
        now = datetime.now(timezone.utc)

        if race.office.type == OfficeType.HOUSE and race.office.district is not None:
            wanted_district = str(race.office.district).lstrip("0") or "0"
            candidate_dicts: list[dict] = []
            pct_reporting = 0.0
            for table in data.get("districtTables") or []:
                for r in table.get("races") or []:
                    nbc_district = str(r.get("district") if r.get("district") is not None else "").lstrip("0") or "0"
                    if nbc_district != wanted_district:
                        continue
                    parties = {c.get("party") for c in r.get("candidates") or []}
                    if nbc_party not in parties:
                        continue
                    candidate_dicts = r.get("candidates") or []
                    pct_reporting = self._percent_in_fraction(r)
        else:
            candidate_dicts = []
            pct_reporting = 0.0
            for r in data.get("races") or []:
                summary = r.get("summary") or {}
                parties = {c.get("party") for c in summary.get("candidates") or []}
                if nbc_party not in parties:
                    continue
                candidate_dicts = summary.get("candidates") or []
                pct_reporting = self._percent_in_fraction(summary)

        calls = [c for c in (nbc_client.candidate_call(c) for c in candidate_dicts) if c is not None]
        total_votes = sum(c.votes for c in calls if c.votes is not None)
        if total_votes <= 0:
            return None

        records: list[RaceResultRecord] = []
        for call in calls:
            if call.votes is None:
                continue
            candidate = nbc_client.match_candidate(call, active)
            if candidate is None:
                continue
            records.append(RaceResultRecord(
                candidate_external_id=candidate.name, county_fips=None, votes=call.votes,
                vote_pct=call.votes / total_votes, pct_reporting=pct_reporting,
                is_final=False, timestamp=now,
            ))
        return records or None


class DelawareResultsProvider(ResultsProvider):
    """Live-results provider for Delaware's official Department of
    Elections results system (elections.delaware.gov -- see
    app/services/delaware_client.py). Two real JSON fetches (statewide +
    by-county) give both the real statewide total AND real per-county
    detail (Delaware's own real three counties: New Castle, Kent,
    Sussex) -- see that module's own docstring for the confirmed real
    JSON API this reads (a real 2026-09-17 site migration replaced the
    real HTML page this provider originally scraped).

    Scoped to the 2026 primary only (this app's standing rule: only
    PRIMARY/special/runoff scrapers are built, never GENERAL). A real 404
    before results are posted means "not posted yet", never fabricated.
    """

    _CACHE_TTL_SECONDS = 60.0
    _YEAR = 2026
    _ELECTION_TYPE = "PR"

    STATE_FIPS_COVERAGE = frozenset({"10"})

    def __init__(self, session_factory, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        self._contests_cache: list | None = None
        self._contests_cache_at: float = 0.0
        self._counties_by_name: dict[str, County] | None = None

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=15.0, follow_redirects=True)
            self._owns_http_client = True
        return self._http_client

    def _counties(self) -> dict[str, County]:
        if self._counties_by_name is None:
            self._counties_by_name = {}
            if self.session_factory is not None:
                db = self.session_factory()
                try:
                    for county in db.query(County).options(load_only(County.fips, County.state_fips, County.name)).filter(County.state_fips == "10").all():
                        self._counties_by_name[county.name] = county
                finally:
                    db.close()
        return self._counties_by_name

    async def _contests(self) -> list | None:
        now = time.monotonic()
        if self._contests_cache is None or now - self._contests_cache_at > self._CACHE_TTL_SECONDS:
            client = (await self._ready_client())
            statewide_rows = await delaware_client.fetch_json(
                client, delaware_client.statewide_json_url(self._YEAR, self._ELECTION_TYPE)
            )
            county_rows = await delaware_client.fetch_json(
                client, delaware_client.county_json_url(self._YEAR, self._ELECTION_TYPE)
            )
            self._contests_cache = (
                delaware_client.contests_for_office(statewide_rows, county_rows) if statewide_rows else None
            )
            self._contests_cache_at = now
        return self._contests_cache

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != "10":  # Delaware
            return None
        if not delaware_client.is_supported_office(race.office.type):
            return None
        if not race.party:
            return None  # every DE contest this app tracks here is partisan

        contests = await self._contests()
        if contests is None:
            return None  # not posted yet -- a real, disclosed gap
        contest = next((c for c in contests if c.office_type == race.office.type), None)
        if contest is None:
            return None

        active = [c for c in race.candidates if not c.withdrawn]
        party_choices = [ch for ch in contest.choices if ch.party == race.party.upper()]
        if not party_choices:
            return None

        counties = self._counties()
        now = datetime.now(timezone.utc)
        records: list[RaceResultRecord] = []

        state_total = sum(ch.state_votes for ch in party_choices)
        if state_total <= 0:
            return None
        for choice in party_choices:
            candidate = delaware_client.match_candidate(choice.raw_name, active)
            if candidate is None:
                continue
            records.append(RaceResultRecord(
                candidate_external_id=candidate.name, county_fips=None, votes=choice.state_votes,
                vote_pct=choice.state_votes / state_total, pct_reporting=contest.pct_reporting,
                is_final=False, timestamp=now,
            ))
        if not records:
            return None

        # Real per-county detail -- the same page/fetch as the statewide
        # total above (see class docstring), so this is never gated on any
        # separate certification step.
        for county_name, county in counties.items():
            county_total = sum(ch.county_votes.get(county_name, 0) for ch in party_choices)
            if county_total <= 0:
                continue
            for choice in party_choices:
                candidate = delaware_client.match_candidate(choice.raw_name, active)
                if candidate is None:
                    continue
                votes = choice.county_votes.get(county_name, 0)
                records.append(RaceResultRecord(
                    candidate_external_id=candidate.name, county_fips=county.fips, votes=votes,
                    vote_pct=votes / county_total, pct_reporting=contest.pct_reporting,
                    is_final=False, timestamp=now,
                ))

        return records


# NH's own results workbooks (see new_hampshire_client's module docstring)
# carry no real reporting-progress figure at all -- no "Counties/Precincts
# Reporting: X of Y" line anywhere on the real results page (confirmed
# live 2026-08-20). Rather than assume 1.0 (which would risk this app's
# own arithmetic clinch check firing on a real still-in-progress county
# count) or overstate a guessed fraction, this is left at a real,
# disclosed 0.0 -- NH races rely on the provider's own eventual
# is_final=True (once the file is confirmed final) or a manual/other-
# source call, same conservative "never overstate" rule this app applies
# whenever a source gives no real progress signal.
_NH_PCT_REPORTING = 0.0


class NewHampshireResultsProvider(ResultsProvider):
    """Live-results provider for New Hampshire's official Secretary of
    State results (sos.nh.gov -- see app/services/new_hampshire_client.py).
    A single workbook fetch gives both the real statewide total AND real
    per-town detail -- NH's counties have no election-administration role
    of their own (same real situation as Maine/Rhode Island/Connecticut/
    Vermont/Massachusetts, see app/geo/load_boundaries.py's
    TOWN_LEVEL_STATE_FIPS); the workbook's own "Sum"/"summary" county-
    subtotal sheet is just an extra rollup, not the real reporting unit
    (see new_hampshire_client.parse_workbook's own docstring for the full
    real sheet-shape details this class relies on).

    Scoped to the 2026 primary only (this app's standing rule: only
    PRIMARY/special/runoff scrapers are built, never GENERAL). A real 403/
    404 before election night (confirmed live 2026-08-20) means "not
    posted yet", never fabricated.
    """

    _CACHE_TTL_SECONDS = 60.0
    _YEAR = 2026

    STATE_FIPS_COVERAGE = frozenset({"33"})

    def __init__(self, session_factory, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        # party -> (cached_at, {(office_type, district): [NewHampshireChoiceResult]})
        self._choices_cache: dict[str, tuple[float, dict]] = {}
        self._counties_by_name: dict[str, County] | None = None

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=20.0, follow_redirects=True)
            self._owns_http_client = True
        return self._http_client

    def _counties(self) -> dict[str, County]:
        if self._counties_by_name is None:
            self._counties_by_name = {}
            if self.session_factory is not None:
                db = self.session_factory()
                try:
                    for county in db.query(County).options(load_only(County.fips, County.state_fips, County.name)).filter(County.state_fips == "33").all():
                        self._counties_by_name[county.name] = county
                finally:
                    db.close()
        return self._counties_by_name

    async def _choices_by_office(self, party: str) -> dict:
        now = time.monotonic()
        cached = self._choices_cache.get(party)
        if cached is not None and now - cached[0] <= self._CACHE_TTL_SECONDS:
            return cached[1]

        client = (await self._ready_client())
        page_url = new_hampshire_client.results_page_url(self._YEAR, party)
        html = await new_hampshire_client.fetch_results_html(client, page_url)
        # A statewide office's real files are now one per county (see
        # find_result_files's own docstring), so more than one file can
        # share the same (office_type, district) key -- accumulated here,
        # then merged back into one real whole-state candidate list per key.
        raw_by_office: dict = {}
        if html is not None:
            for f in new_hampshire_client.find_result_files(html):
                content = await new_hampshire_client.fetch_workbook_bytes(client, f.url, page_url)
                if content is None:
                    continue
                raw_by_office.setdefault((f.office_type, f.district), []).append(
                    new_hampshire_client.parse_workbook(content)
                )
        by_office = {key: new_hampshire_client.merge_choice_results(files) for key, files in raw_by_office.items()}
        self._choices_cache[party] = (now, by_office)
        return by_office

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != "33":  # New Hampshire
            return None
        if not new_hampshire_client.is_supported_office(race.office.type):
            return None
        if not race.party:
            return None  # every NH contest this app tracks here is partisan

        by_office = await self._choices_by_office(race.party.upper())
        # race.office.district is stored zero-padded ("01"); NH's own real
        # file-link district (see find_result_files, _DISTRICT_RE) is a
        # bare digit string ("1") -- strip padding on both sides before
        # matching, same convention as rhode_island_client's own district
        # comparison (see results_provider.RhodeIslandResultsProvider._match).
        district_key = (race.office.district or "").lstrip("0") or None
        choices = by_office.get((race.office.type, district_key))
        if not choices:
            return None  # not posted yet, or a real district/office this file doesn't cover

        # NH's semi-closed primary lets a candidate from the OTHER party
        # appear as a real write-in on this ballot (see client module
        # docstring) -- only this race's own real party's candidates are
        # ever considered, regardless of which party's page the workbook
        # came from.
        party_choices = [c for c in choices if c.party == race.party.upper()]
        if not party_choices:
            return None

        active = [c for c in race.candidates if not c.withdrawn]
        counties = self._counties()
        now = datetime.now(timezone.utc)
        records: list[RaceResultRecord] = []

        state_total = sum(c.state_votes for c in party_choices)
        if state_total <= 0:
            return None
        for choice in party_choices:
            candidate = new_hampshire_client.match_candidate(choice.raw_name, active)
            if candidate is None:
                continue
            records.append(RaceResultRecord(
                candidate_external_id=candidate.name, county_fips=None, votes=choice.state_votes,
                vote_pct=choice.state_votes / state_total, pct_reporting=_NH_PCT_REPORTING,
                is_final=False, timestamp=now,
            ))
        if not records:
            return None

        for town_name, town in counties.items():
            town_total = sum(c.town_votes.get(town_name, 0) for c in party_choices)
            if town_total <= 0:
                continue
            for choice in party_choices:
                candidate = new_hampshire_client.match_candidate(choice.raw_name, active)
                if candidate is None:
                    continue
                votes = choice.town_votes.get(town_name, 0)
                records.append(RaceResultRecord(
                    candidate_external_id=candidate.name, county_fips=town.fips, votes=votes,
                    vote_pct=votes / town_total, pct_reporting=_NH_PCT_REPORTING,
                    is_final=False, timestamp=now,
                ))

        return records


class MassachusettsResultsProvider(ResultsProvider):
    """Live-results provider for Massachusetts's real per-town results --
    see app/services/massachusetts_client.py's module docstring for why
    there is no unified statewide feed, and its real, disclosed
    uncertainty about the state-primary page shape (every parser is
    verified against that town's current MUNICIPAL results only).

    Only ever returns data for a town with a real, hand-written parser in
    massachusetts_client.TOWN_PARSERS -- every other one of MA's real 351
    towns is a genuine, disclosed gap, same "real coverage for what's
    configured" rule as MichiganCountyResultsProvider. Statewide totals
    are the real SUM of whatever configured towns have reported so far --
    never presented as complete coverage, since most of the state's real
    351 towns aren't configured.
    """

    _CACHE_TTL_SECONDS = 60.0

    STATE_FIPS_COVERAGE = frozenset({"25"})

    def __init__(self, session_factory, http_client: httpx.AsyncClient | None = None):
        self.session_factory = session_factory
        self._http_client = http_client
        # town name -> (cached_at, list[TownContest] | None)
        self._town_cache: dict[str, tuple[float, list | None]] = {}
        self._counties_by_name: dict[str, County] | None = None

    def _client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=15.0)
            self._owns_http_client = True
        return self._http_client

    def _counties(self) -> dict[str, County]:
        if self._counties_by_name is None:
            self._counties_by_name = {}
            if self.session_factory is not None:
                db = self.session_factory()
                try:
                    for county in db.query(County).options(load_only(County.fips, County.state_fips, County.name)).filter(County.state_fips == "25").all():
                        self._counties_by_name[county.name] = county
                finally:
                    db.close()
        return self._counties_by_name

    async def _town_contests(self, town_name: str) -> list | None:
        now = time.monotonic()
        cached = self._town_cache.get(town_name)
        if cached is not None and now - cached[0] <= self._CACHE_TTL_SECONDS:
            return cached[1]
        config = massachusetts_client.TOWN_PARSERS.get(town_name)
        contests = None
        if config is not None:
            fetch = (
                massachusetts_client.fetch_results_pdf_text
                if config.content_type == "pdf"
                else massachusetts_client.fetch_results_html
            )
            text = await fetch((await self._ready_client()), config.results_url)
            if text is not None:
                contests = config.parser(text)
        self._town_cache[town_name] = (now, contests)
        return contests

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        if race.office.state_fips != "25":  # Massachusetts
            return None
        if race.office.type not in (OfficeType.SENATE, OfficeType.HOUSE, OfficeType.GOVERNOR):
            return None
        if not race.party:
            return None  # every MA contest this app tracks here is partisan

        active = [c for c in race.candidates if not c.withdrawn]
        counties = self._counties()
        now = datetime.now(timezone.utc)
        records: list[RaceResultRecord] = []

        for town_name, county in counties.items():
            contests = await self._town_contests(town_name)
            if not contests:
                continue
            # A real district match is only required when the SOURCE
            # document itself named one (TownContest.district is not
            # None) -- the ordinary case (every town wired in so far) has
            # no district on either side and matches on office_type/party
            # alone, same as before this real gap was found and fixed
            # (see TownContest.district's own docstring: a town spanning
            # more than one real U.S. House district, e.g. Bedford's own
            # MA-05/MA-06 split, would otherwise silently match whichever
            # of its two real HOUSE contests happened to come first,
            # regardless of which district this specific Race actually is).
            match = next(
                (
                    c for c in contests
                    if c.office_type == race.office.type
                    and c.party == race.party.upper()
                    and (c.district is None or c.district == race.office.district)
                ),
                None,
            )
            if match is None:
                continue
            town_total = sum(ch.votes for ch in match.choices)
            if town_total <= 0:
                continue
            for choice in match.choices:
                candidate = massachusetts_client.match_candidate(choice.raw_name, active)
                if candidate is None:
                    continue
                records.append(RaceResultRecord(
                    candidate_external_id=candidate.name, county_fips=county.fips, votes=choice.votes,
                    vote_pct=choice.votes / town_total, pct_reporting=choice.pct_reporting,
                    is_final=False, timestamp=now,
                ))

        return records or None


class CompositeResultsProvider(ResultsProvider):
    """Dispatches to whichever configured provider actually covers a race's
    state, trying each in order and falling back to `UnavailableResultsProvider`
    (never fabricating data just because every real provider came up empty).
    """

    def __init__(self, providers: list[ResultsProvider]):
        self._providers = providers

    @property
    def providers(self) -> list[ResultsProvider]:
        return list(self._providers)

    def covers_state(self, state_fips: str) -> bool:
        return any(p.covers_state(state_fips) for p in self._providers)

    def covers_race(self, race: Race) -> bool:
        return any(p.covers_race(race) for p in self._providers_for(race))

    def _providers_for(self, race: Race) -> list[ResultsProvider]:
        """A city's mayoral race is read by the city provider only: every feed here that names no states would otherwise be asked about it."""
        if getattr(race.office, 'state_fips', None) not in LOCAL_PLACE_FIPS:
            return self._providers
        return [p for p in self._providers if p.STATE_FIPS_COVERAGE == LOCAL_PLACE_FIPS]

    def state_legislative_states(self) -> frozenset[str]:
        out: set[str] = set()
        for provider in self._providers:
            out |= provider.state_legislative_states()
        return frozenset(out)

    def start_background_tasks(self) -> None:
        for provider in self._providers:
            provider.start_background_tasks()

    async def aclose(self) -> None:
        for provider in self._providers:
            try:
                await provider.aclose()
            except Exception:                         # one provider failing to close must not leave the others open
                pass

    async def fetch_results(self, race: Race) -> list[RaceResultRecord] | None:
        state_fips = race.office.state_fips
        # The two national general-election feeds (civicapi.org and the NBC/NPR secondary) cover the same races and lag each other by minutes: the first one that answered used to win
        # outright, so a slow feed hid a fresher one (election night 2026-11-03: New Hampshire had 2 towns from civicapi.org while NBC already had 9). For a GENERAL race both are asked
        # and the one carrying MORE counted votes (cumulative counts only grow, so more = fresher) is used whole -- never mixed row by row.
        from app.services.statewide_secondary import StatewideSecondaryResultsProvider
        from app.services.us_general_results import CivicGeneralResultsProvider

        feed_types = (CivicGeneralResultsProvider, StatewideSecondaryResultsProvider)
        feeds: list[list[RaceResultRecord]] = []
        for provider in self._providers_for(race):
            if not provider.covers_state(state_fips):
                continue  # declared itself out for this state -- no call at all
            if getattr(race.office,'type',None) in {OfficeType.STATE_LEG_UPPER,OfficeType.STATE_LEG_LOWER} and not provider.covers_race(race):
                continue
            if getattr(race, "election_type", None) == ElectionType.GENERAL and not provider.GENERAL_ELECTION_READY:
                continue  # not yet verified for a general-election race: skipping beats risking another stage's numbers
            try:
                result = await provider.fetch_results(race)
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                logging.getLogger(__name__).warning('results provider %s rejected race %s: %s', type(provider).__name__, race.id, type(exc).__name__)
                continue
            if result is not None and getattr(race, "election_type", None) == ElectionType.GENERAL and getattr(race, "candidates", None):
                from app.services.us_general_results import mapped_official_records
                result = await asyncio.to_thread(mapped_official_records, race, result)
            if result is not None:
                rows = [replace(row,source_provider=row.source_provider or type(provider).__name__) for row in result]
                if isinstance(provider, feed_types) and getattr(race, "election_type", None) == ElectionType.GENERAL:
                    feeds.append(rows)
                    continue
                return rows
        if feeds:
            best = max(feeds, key=_counted_votes)       # max() keeps the earlier feed on a tie
            # A network projection travels with the race, whichever feed carries the freshest numbers.
            projected = {r.candidate_id for feed in feeds for r in feed if r.network_call and r.county_fips is None and r.candidate_id is not None}
            if projected:
                best = [replace(r, network_call=True) if r.county_fips is None and r.candidate_id in projected else r for r in best]
            return best
        return None


def _counted_votes(rows: list[RaceResultRecord]) -> tuple[int, int]:
    """(statewide votes counted, units with votes): how much of the count a feed's answer carries."""
    statewide = sum(r.votes or 0 for r in rows if r.county_fips is None)
    units = len({r.county_fips for r in rows if r.county_fips is not None and (r.votes or 0) > 0})
    return statewide, units


# Providers verified to read the election held on the race's own date (see GENERAL_ELECTION_READY). Evidence per entry:
#  AP (dated API), Mock (tests), EnhancedVoting/Georgia/RhodeIslandV2/Connecticut (look the election up by race.election_date on the platform), Oklahoma (URL carries the race date).
#  Alaska (enr/26GENR feed: State House districts, plus the statewide Senate/House/Governor races with their by-State-House-district precinct rows).
# NcsbeResultsProvider (ncsbe_client.py) sets its own flag. Every other bespoke provider stays off for generals until its Nov 3 feed is verified and tested.
for _verified in (AlaskaResultsProvider, APResultsProvider, MockResultsProvider, EnhancedVotingResultsProvider, GeorgiaResultsProvider, RhodeIslandV2ResultsProvider, ConnecticutResultsProvider, OklahomaResultsProvider):
    _verified.GENERAL_ELECTION_READY = True


def get_results_provider() -> ResultsProvider:
    """Factory: picks a provider based on environment configuration."""
    api_key = os.environ.get("AP_ELECTIONS_API_KEY")
    if api_key:
        return APResultsProvider(api_key)

    from app.db import SessionLocal  # local import: avoid a module-load-time cycle with app.db
    from app.services.ncsbe_client import NcsbeResultsProvider  # imports this module, so it cannot be imported at the top
    from app.services.us_general_results import CivicGeneralResultsProvider
    from app.services.statewide_secondary import StatewideSecondaryResultsProvider,JointTicketResultsProvider
    from app.services.live_priority import LivePriorityResultsProvider
    from app.services.official_legislative import OfficialLegislativeResultsProvider
    from app.services.louisiana_results import LouisianaResultsProvider
    from app.services.new_mexico_client import NewMexicoResultsProvider
    from app.services.dc_ballot_results import DCBallotResultsProvider
    from app.services.city_elections import CityResultsProvider

    secondary = StatewideSecondaryResultsProvider()

    provider = CompositeResultsProvider([
        CityResultsProvider(SessionLocal),                        # city mayoral races, and nothing else
        DCBallotResultsProvider(),
        LouisianaResultsProvider(),
        NewMexicoResultsProvider(session_factory=SessionLocal),   # New Mexico's official county-level feed for the statewide offices / measures no other feed carries

        OfficialLegislativeResultsProvider(),
        NcsbeResultsProvider(session_factory=SessionLocal),     # North Carolina: official NCSBE precinct file (Nov 3 general only; see ncsbe_client)
        ClarityResultsProvider(SessionLocal),
        NbcSouthCarolinaSenateSpecialResultsProvider(session_factory=SessionLocal),
        EnhancedVotingResultsProvider(SessionLocal),
        KansasResultsProvider(session_factory=SessionLocal),
        MichiganCountyResultsProvider(SessionLocal),
        ConnecticutResultsProvider(SessionLocal),
        AlaskaResultsProvider(),
        FloridaResultsProvider(SessionLocal),
        CaliforniaResultsProvider(SessionLocal),
        WyomingResultsProvider(session_factory=SessionLocal),
        OklahomaResultsProvider(session_factory=SessionLocal),
        GeorgiaResultsProvider(session_factory=SessionLocal),
        RhodeIslandV2ResultsProvider(session_factory=SessionLocal),
        RhodeIslandResultsProvider(session_factory=SessionLocal),
        NbcRhodeIslandFallbackResultsProvider(),
        DelawareResultsProvider(session_factory=SessionLocal),
        NewHampshireResultsProvider(session_factory=SessionLocal),
        MassachusettsResultsProvider(session_factory=SessionLocal),
        CivicGeneralResultsProvider(persist=True),     # remembers which contests it already validated, so a restart does not re-check ~6,500 of them
        secondary,
    ])
    priority = LivePriorityResultsProvider(provider,secondary)
    provider._providers.insert(0,JointTicketResultsProvider(SessionLocal,priority))
    return priority
