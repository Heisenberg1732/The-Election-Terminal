"""Decides when a race no longer covered by a provider's own certification
signal can still be called -- CallBasis.MATH_CLINCHED (see
app/models/election.py).

Most of this app's live-results providers are real-time scrapers of a
state's own election-night reporting feed, not that state's LATER
certified canvass -- several of them (Florida, and any future scraper that
behaves the same way) never emit is_final=True at all, since the site they
scrape only ever shows in-progress counts. Left alone, a race fed only by
one of those providers would sit at RaceStatus.LIVE forever, even long
after the outcome is no longer realistically in doubt.

The rule here is deliberately NOT a statistical/demographic projection
(no county-lean modeling, no exit polls, nothing like AP's or Decision Desk
HQ's real call desks) -- it is pure arithmetic on this app's own real,
already-disclosed numbers: a race is only called when the leading
candidate's actual counted votes already exceed what the second-place
candidate could reach even winning EVERY realistically outstanding vote.
That is a mathematical impossibility-of-a-comeback check, not a
prediction, so it never "guesses" an outcome -- see
is_mathematically_clinched's docstring for the exact formula and its
two safety margins.

This never overrides a provider that DOES certify (CallBasis.PROVIDER_FINAL
always wins -- see live_updater.poll_once) and never appears with the same
"FINAL" language a certified result gets in the UI (see
map_app.js's raceStatusLabel-style disclosure), matching this app's
established pattern of never letting a modeled/estimated number look like
a sourced one (the Margin Map's own modeled-scenario badge is the same
idea).
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone

import httpx
from sqlalchemy import func,select,or_,case
from sqlalchemy.orm import Session, aliased, joinedload

from app.models.election import (
    STATE_LEGISLATIVE_OFFICE_TYPES,
    CallBasis, Candidate, ElectionType, Office, OfficeType, Race, RaceStatus, ResultSnapshot,
)
from app.services import alaska_client, blanket_primary_states, runoff_states, turnout_service
from app.services.local_places import LOCAL_PLACE_FIPS

# The cycles whose races list whoever has declared (loaded long before filing closes). Until this close to its election, such a race with one name on it is a
# list still being filled, never an uncontested seat. (Elsewhere a primary with one filed name is unopposed from the moment filing closes, as before.)
DECLARED_ONLY_YEARS = frozenset({2027, 2028})
BALLOT_SETTLED_BEFORE_ELECTION = timedelta(days=60)


def _election_year(race: Race) -> int | None:
    day = getattr(race, "election_date", None)
    return day.year if day else None


def ballot_unsettled(race: Race, today: date | None = None) -> bool:
    office = getattr(race, "office", None)
    if office is not None and office.state_fips in LOCAL_PLACE_FIPS and getattr(race, "status", None) != RaceStatus.CALLED:
        return True                              # a city's list is who has declared until the count decides it, however near the day: one name is never an uncontested winner
    return _election_year(race) in DECLARED_ONLY_YEARS and race.election_date - (today or date.today()) > BALLOT_SETTLED_BEFORE_ELECTION


def same_cycle_races(race: Race) -> list[Race]:
    """The office's races of the same election year. One Office row carries every cycle's races, and the relationship loads them all."""
    return [r for r in race.office.races if _election_year(r) == _election_year(race)]

# Never call a race before at least this fraction of precincts have
# reported. Early-reporting precincts are not a random sample of the whole
# electorate (mail vs. election-day ballots, urban vs. rural counties, etc.
# routinely report on different schedules), so the expected-votes-left
# extrapolation this rule leans on is too unreliable to hang a call on
# before there's a real, substantial base of actual counted votes.
MIN_PCT_REPORTING_FOR_CLINCH = 0.50

# Even at 100% precincts reporting, hold back at least this fraction of
# total counted votes as a floor on "outstanding" -- a provider's own
# uncertified 100%-of-precincts figure has repeatedly NOT meant "every
# vote is in" in real elections (provisional ballots, military/overseas
# ballots, and mail-ballot curing periods routinely extend past the last
# precinct reporting same-day totals). Only a provider's own is_final=True
# is treated as truly zero outstanding votes (see CallBasis.PROVIDER_FINAL,
# which always takes precedence over this module entirely).
UNCOUNTED_BALLOT_SAFETY_MARGIN = 0.005


# pct_reporting only supports a math-clinch call when it measures progress of the VOTE: precincts reporting, or votes counted against an expected total. A figure built
# from COUNTIES that have any votes at all ("counties_reporting", a derived fallback) overstates completeness -- most counties report something early while a small share
# of the vote is in -- so a call extrapolated from it could be wrong. Rows on that basis never feed a clinch decision (the race simply stays uncalled until a source's own
# is_final / a call service decides). Unknown or precinct/expected-vote bases behave exactly as before.
_BASES_THAT_CANNOT_SUPPORT_A_CLINCH = frozenset({"counties_reporting", "source_progress"})
# A source-progress feed (the Civic API) never reports above 99.9% of its estimated vote -- its own "100%" is stored as 0.999. At or above this the count is complete by the source's own measure.
COMPLETE_SOURCE_PROGRESS = 0.999


def _clinch_pct_reporting(rows, *, complete_source_progress: bool = False) -> float | None:
    """The representative pct_reporting of statewide rows for a clinch decision, or None when their basis cannot support one.

    `complete_source_progress`: a state legislative race counted by a feed that reports only an ESTIMATE of the vote counted ("source_progress", the Civic API / official legislative feeds)
    may be called once that feed says the count is COMPLETE (every statewide row at or above COMPLETE_SOURCE_PROGRESS) -- the usual margin floor over the 0.5% safety allowance still applies in the clinch rule. A partial
    estimate never supports a clinch, and a count of counties with any votes ("counties_reporting") never does, complete or not."""
    rows = list(rows)
    statewide = [row for row in rows if getattr(row, "county_fips", None) is None]
    bases = {getattr(row, "reporting_basis", None) for row in statewide}
    if "counties_reporting" in bases:
        return None
    if "source_progress" in bases:
        reported = [row.pct_reporting for row in statewide]
        if complete_source_progress and reported and all(p is not None and p >= COMPLETE_SOURCE_PROGRESS for p in reported):
            return 1.0
        return None
    return next((row.pct_reporting for row in rows if row.pct_reporting is not None), None)


def _majority_pct_reporting(rows) -> float | None:
    """The progress figure the "no one can still reach a majority" test may use: any vote-progress basis, source estimates included (that test needs a gap of whole tens of points, which an
    estimate cannot flip), but never a count of counties with any votes at all."""
    rows = [r for r in rows if getattr(r, "county_fips", None) is None]
    if any(getattr(r, "reporting_basis", None) == "counties_reporting" for r in rows):
        return None
    return next((r.pct_reporting for r in rows if r.pct_reporting is not None), None)


def estimated_outstanding_votes(total_votes: int, pct_reporting: float) -> float:
    """Same extrapolation method as routes_map._precinct_ratio_votes_left
    (votes-so-far implies a rate; project that rate across the unreported
    fraction), floored by UNCOUNTED_BALLOT_SAFETY_MARGIN so a 100%-
    precincts-reporting-but-uncertified race is never treated as having
    zero real votes left outstanding."""
    raw = total_votes * (1 - pct_reporting) / pct_reporting if pct_reporting < 1.0 else 0.0
    return max(raw, total_votes * UNCOUNTED_BALLOT_SAFETY_MARGIN)


def is_mathematically_clinched(votes_by_candidate: list[int], pct_reporting: float | None) -> bool:
    """True only when the leader's real counted votes already exceed the
    second-place candidate's real counted votes PLUS every realistically
    outstanding vote (see estimated_outstanding_votes) -- i.e. it is
    already mathematically impossible, not just unlikely, for second place
    to catch up. Pure arithmetic on real numbers, never a prediction.

    False whenever there isn't enough real signal to safely apply that
    arithmetic to: no pct_reporting, below MIN_PCT_REPORTING_FOR_CLINCH,
    fewer than two candidates with votes, or zero total votes.
    """
    if pct_reporting is None or pct_reporting < MIN_PCT_REPORTING_FOR_CLINCH:
        return False
    if len(votes_by_candidate) < 2:
        return False
    total_votes = sum(votes_by_candidate)
    if total_votes <= 0:
        return False
    ranked = sorted(votes_by_candidate, reverse=True)
    leader, second = ranked[0], ranked[1]
    outstanding = estimated_outstanding_votes(total_votes, pct_reporting)
    return leader > second + outstanding


def is_majority_unreachable(votes_by_candidate: list[int], pct_reporting: float | None, is_final: bool = False) -> bool:
    """True when no candidate can still finish above 50% -- a runoff is certain under a majority-or-runoff rule. A final count settles it from the totals alone; otherwise the leader's votes plus
    every realistically outstanding vote (estimated_outstanding_votes) must still fall short of half the eventual total. Same extrapolation as the clinch rules, never a prediction."""
    votes = [v for v in votes_by_candidate if v is not None]
    total = sum(votes)
    if len(votes) < 2 or total <= 0:
        return False
    leader = max(votes)
    if is_final:
        return leader * 2 <= total
    if pct_reporting is None or pct_reporting < MIN_PCT_REPORTING_FOR_CLINCH:
        return False
    outstanding = estimated_outstanding_votes(total, pct_reporting)
    return (leader + outstanding) * 2 <= total + outstanding


def is_majority_clinched(votes_by_candidate: list[int], pct_reporting: float | None) -> bool:
    """True only when the leader's real counted votes already exceed 50% of
    the real eventual total (current total + every realistically outstanding
    vote, see estimated_outstanding_votes) -- i.e. it is already impossible
    for the leader to finish at or below a majority, regardless of how
    outstanding votes split. Distinct from is_mathematically_clinched, which
    only guarantees FIRST PLACE (a plurality) -- not enough for a
    majority-runoff state (see runoff_states.py), where finishing first
    without an outright majority still means a runoff, not a win.

    For a real two-candidate field these two checks are mathematically
    identical -- there is no way to out-vote the only opponent, accounting
    for outstanding votes, without also clearing 50% of the eventual total.
    So this only changes behavior once there are 3+ real candidates, exactly
    where a majority-runoff state's real distinction actually matters (a
    runoff race itself, always ~2 candidates by construction, is unaffected
    either way).
    """
    if pct_reporting is None or pct_reporting < MIN_PCT_REPORTING_FOR_CLINCH:
        return False
    real_votes = [v for v in votes_by_candidate if v is not None]
    if not real_votes:
        return False
    total_votes = sum(real_votes)
    if total_votes <= 0:
        return False
    leader = max(real_votes)
    outstanding = estimated_outstanding_votes(total_votes, pct_reporting)
    eventual_total = total_votes + outstanding
    return leader > 0.5 * eventual_total


def top_n_clinched_indices(votes_by_candidate: list[int], pct_reporting: float | None, n: int) -> list[int]:
    """Indices (into votes_by_candidate, in the same order given) of every
    candidate individually guaranteed a top-N finish -- their own real
    counted votes already exceed the (N+1)th-place candidate's real counted
    votes PLUS every realistically outstanding vote, so nobody currently
    outside the top N can possibly catch them, regardless of their own
    exact rank within the top N. This is deliberately a PER-CANDIDATE
    check, not an all-or-nothing "is the whole top-N group decided" one:
    a big early leader can lock in their own spot long before the fight
    for the Nth spot itself is resolved -- confirmed against real 2026
    Alaska Senate primary reporting, where NBC called Mary Peltola and Dan
    Sullivan individually well before the fight for the other two spots in
    that real top-four blanket primary was decided (see
    app/services/blanket_primary_states.py). An all-or-nothing check would
    have shown nobody as advancing at all until that entire fight resolved
    -- checking only the Nth-place candidate specifically is really just
    the special case where this returns all N positions at once, since
    everyone above the Nth-place candidate already trivially has more
    votes than they do.

    Same real-arithmetic, non-predictive reasoning and thresholds as
    is_mathematically_clinched. Never used to declare an outright winner.
    Only meaningful with more than N real candidates -- with N or fewer,
    there's no threat outside the top N to rule out at all, so this
    returns [] rather than a vacuous "everyone's clinched".
    """
    if pct_reporting is None or pct_reporting < MIN_PCT_REPORTING_FOR_CLINCH:
        return []
    if len(votes_by_candidate) <= n:
        return []
    total_votes = sum(votes_by_candidate)
    if total_votes <= 0:
        return []
    order = sorted(range(len(votes_by_candidate)), key=lambda i: votes_by_candidate[i], reverse=True)
    outstanding = estimated_outstanding_votes(total_votes, pct_reporting)
    bound = votes_by_candidate[order[n]] + outstanding  # (N+1)th-place's real votes, plus outstanding
    return [i for i in order[:n] if votes_by_candidate[i] > bound]


def is_top_n_clinched(votes_by_candidate: list[int], pct_reporting: float | None, n: int) -> bool:
    """True only when the ENTIRE top-N group is simultaneously locked in --
    i.e. top_n_clinched_indices returns all N of them at once. Most callers
    that want to show individual candidates as they clinch (not wait for
    every spot to resolve together) should use top_n_clinched_indices
    directly instead -- see that function's docstring for why."""
    return len(top_n_clinched_indices(votes_by_candidate, pct_reporting, n)) >= n


def is_top_two_clinched(votes_by_candidate: list[int], pct_reporting: float | None) -> bool:
    """is_top_n_clinched with n=2 -- kept as its own name since every
    majority-runoff call site (see runoff_states.py) reads more clearly as
    "top two" than "top n=2"."""
    return is_top_n_clinched(votes_by_candidate, pct_reporting, 2)


def call_state(votes_by_candidate: list[int], pct_reporting: float | None, is_final: bool) -> str | None:
    """Race-level label for the UI (see callStateHtml in map_app.js):
      - None: either a provider has already certified this race (is_final
        -- the plain "FINAL"/"WINNER" language already covers it, no extra
        label needed), there's no real vote data to characterize at all, or
        only one real candidate is running at all (a real, certain,
        uncontested outcome from the moment of filing — see
        routes_map.py's own separate "uncontested" branch for the
        zero-vote-data case; this covers the same real fact for a race
        that DOES have vote-data rows, e.g. a lone candidate's real 100%
        tally — nothing here is ever "too close" or "too early" to call
        when there was only ever one name on the ballot).
      - "clinched": is_mathematically_clinched is true -- an outright
        winner can be projected (CallBasis.MATH_CLINCHED).
      - "too_early": real polls-closed data exists but reporting hasn't
        reached MIN_PCT_REPORTING_FOR_CLINCH yet -- including a real 0%
        (just-closed) race, which is squarely what "too early to call"
        means in ordinary broadcast usage, not a separate case.
      - "too_close": reporting has passed that threshold but the race
        isn't mathematically decided yet -- a real margin exists, but it
        isn't yet larger than the real outstanding vote could still close.
    """
    if is_final:
        return None
    real_votes = [v for v in votes_by_candidate if v is not None]
    if len(real_votes) < 2:
        return None
    total_votes = sum(real_votes)
    if total_votes <= 0:
        return None
    if is_mathematically_clinched(votes_by_candidate, pct_reporting):
        return "clinched"
    if pct_reporting is None or pct_reporting < MIN_PCT_REPORTING_FOR_CLINCH:
        return "too_early"
    return "too_close"


def _snapshot_authority_key(s: ResultSnapshot) -> tuple:
    """Ranks how authoritative a single ResultSnapshot row is, for picking
    the best one per candidate when more than one exists for the same
    race + geographic unit (see best_snapshot_per_candidate). Deliberately
    NOT just "latest timestamp" -- a real, confirmed regression (2026-08-22:
    Oregon's US Senate primaries, plus 67 other races across ~20 states,
    all loaded via ingestion/load_civicapi.py): a later ingestion pull can
    return a LESS complete snapshot than an earlier one already sourced.
    Oregon's real GOP Senate primary winner, David Brock Smith, had a real,
    certified is_final=True/100%-reporting row from election night silently
    outranked by a later, incomplete 86%-reporting, non-final re-pull, purely
    because it carried a newer timestamp -- civicAPI's own `last_updated`
    field does not always track real completeness. Completeness/finality is
    checked FIRST here; timestamp only breaks a genuine tie between two
    equally authoritative rows.

    Priority, each a stronger signal than the one after it:
      1. Has a real vote count at all (a None-votes row is a placeholder,
         never real data, regardless of its other flags).
      2. is_final -- once a source has actually certified/called this
         candidate's number, that's never automatically outranked by a
         later, less-final re-pull (matches this app's own established
         "once CALLED, stays CALLED" philosophy -- see
         live_updater.poll_once and ingestion/finalize_stale_primaries.py).
      3. pct_reporting -- more of the real vote counted is more authoritative.
      4. timestamp -- breaks a genuine tie between two rows that are
         otherwise equally complete/final (the ordinary live-polling case:
         a fresher pull at the same completeness level).
    """
    return (
        s.votes is not None,
        bool(s.is_final),
        s.pct_reporting if s.pct_reporting is not None and getattr(s,'reporting_basis',None)!='source_progress' else -1.0,
        s.timestamp,
    )


def best_snapshot_per_candidate(snapshots: list[ResultSnapshot]) -> dict[int, ResultSnapshot]:
    """The single most authoritative ResultSnapshot per candidate_id from a
    flat list already scoped to one race + one geographic unit (statewide,
    or one specific county/district) -- shared by every caller that used to
    independently pick "latest by timestamp" (routes_map.py's
    state_counties_geojson/district_counties_geojson/_ap_style_projected_
    winner/_round_summary, ticker_service.py, and this module's own
    statewide_latest_snapshots below) so all of them are provably judging
    the exact same real number per candidate, immune to the same
    2026-08-22 regression -- see _snapshot_authority_key's own docstring.
    """
    best: dict[int, ResultSnapshot] = {}
    from app.services.reviewed_candidate_aliases import deduplicate_snapshots
    for s in deduplicate_snapshots(snapshots):
        current = best.get(s.candidate_id)
        if current is None or _snapshot_authority_key(s) > _snapshot_authority_key(current):
            best[s.candidate_id] = s
    return best


def latest_snapshot_map(db: Session, race_id: int) -> dict[tuple[str | None, int], ResultSnapshot]:
    """The single most authoritative ResultSnapshot per (county_fips,
    candidate_id) for this race -- statewide (county_fips None) and every
    per-county/district row alike -- computed by indexed SQL lookups
    instead of loading this race's ENTIRE snapshot history into Python
    first and throwing almost all of it away.

    A real, confirmed gap this closes (2026-08-27): a live race can
    accumulate a very large snapshot history over a multi-day count --
    Alaska's 2026 Senate primary alone sat at 1.27M+ real rows across its 40
    House districts by the time this was found -- and state_counties_geojson
    fetching + ORM-materializing every one of those rows just to keep one
    per (county_fips, candidate_id) made that endpoint take ~25 real seconds,
    reading as "results aren't loading" even though the underlying data was
    fine. Mirrors _snapshot_authority_key's exact priority order (real votes
    present, then is_final, then pct_reporting, then timestamp) so this
    returns the identical row best_snapshot_per_candidate would have picked
    from the full history -- just without ever materializing the rows that
    pick discards. Also the dedup source for live_updater's own write-side
    guard (see _write_matched_snapshots), which is the other half of this
    same fix -- this query alone doesn't stop the underlying table from
    keeps growing without bound.
    """
    from app.services.snapshot_selection import authoritative_snapshots
    from app.services.georgia_results import official_candidate_ids
    roster=official_candidate_ids(race_id,db)
    source_filter=ResultSnapshot.source_provider=='GeorgiaResultsProvider' if roster is not None else None
    return {(s.county_fips, s.candidate_id): s for s in
            authoritative_snapshots(db, ResultSnapshot, race_id,provider_filter=source_filter)}


def best_snapshots_by_county(db: Session, race_id: int) -> dict[str, list[ResultSnapshot]]:
    """The same real per-(county, candidate) "most authoritative snapshot"
    pick as best_snapshot_per_candidate, restricted to real per-county/
    district rows (county_fips populated) -- see latest_snapshot_map for
    the full statewide+per-county version and the real perf gap this closes.
    """
    from app.services.georgia_results import official_candidate_ids
    roster=official_candidate_ids(race_id,db)
    by_county: dict[str, list[ResultSnapshot]] = {}
    for (county_fips, _candidate_id), s in latest_snapshot_map(db, race_id).items():
        if county_fips is not None and (roster is None or s.candidate_id in roster):
            by_county.setdefault(county_fips, []).append(s)
    return by_county


def statewide_latest_snapshots(db: Session, race_id: int) -> list[ResultSnapshot]:
    """The single most authoritative statewide (county_fips IS NULL)
    snapshot per candidate for this race (see best_snapshot_per_candidate)
    -- reused here so the calling decision is judged against the exact
    same numbers the UI itself is showing as this race's current statewide
    standing.

    Selected by the same indexed geographic/candidate lookup as
    latest_snapshot_map (scoped to just the statewide rows, partitioned by
    candidate_id alone since county_fips is constant here) instead of
    loading this race's entire statewide snapshot history into Python and
    reducing it there with best_snapshot_per_candidate. A real race's
    statewide history alone can run into the tens of thousands of rows
    over a multi-day count (see latest_snapshot_map's own docstring for the
    real Alaska per-district example this mirrors) -- this closes the same
    gap for the statewide half of that history. Mirrors
    _snapshot_authority_key's exact priority order (real votes present,
    then is_final, then pct_reporting, then timestamp) so this returns the
    identical rows best_snapshot_per_candidate would have picked from the
    full history -- never simply the newest row.

    NOT a substitute for a race's full round-by-round history (ranked-
    choice tabulation, see routes_map._rcv_summary) -- this collapses to
    one row per candidate, discarding every other round entirely. Callers
    that need that history must keep querying ResultSnapshot directly.
    """
    # A fallback may enumerate candidates that another source does not. Keep a
    # coherent provider's statewide roster, including its unchanged older rows,
    # rather than mixing those extra candidates into a different feed's tally.
    latest_provider=(select(ResultSnapshot.source_provider).join(Race,Race.id==ResultSnapshot.race_id)
        .where(ResultSnapshot.race_id==race_id,ResultSnapshot.county_fips.is_(None),Race.election_type==ElectionType.GENERAL)
        .order_by(ResultSnapshot.is_final.desc(),ResultSnapshot.timestamp.desc(),ResultSnapshot.id.desc()).limit(1).scalar_subquery())
    from app.services.snapshot_selection import authoritative_snapshots
    from app.services.georgia_results import official_candidate_ids
    roster=official_candidate_ids(race_id,db)
    # The reviewed Georgia ledger is published only after a complete official
    # batch commits. Legacy imports sometimes marked unsourced older counts
    # final; that flag must not override the state's newer published returns.
    source_filter=(ResultSnapshot.source_provider=='GeorgiaResultsProvider' if roster is not None else
        or_(latest_provider.is_(None), ResultSnapshot.source_provider == latest_provider))
    rows=authoritative_snapshots(db, ResultSnapshot, race_id, statewide=True,
        provider_filter=source_filter)
    return [row for row in rows if roster is None or row.candidate_id in roster]


def is_statewide_final(db: Session, race_id: int) -> bool:
    """True only when this race's own latest statewide (county_fips IS
    NULL) snapshot per candidate is unanimously real-final -- i.e. the
    race's own authoritative result is certified -- regardless of whether
    any individual county's own row has separately been marked final.

    A real, confirmed gap this closes (2026-08-21):
    ingestion/finalize_stale_primaries.py only ever flips is_final on a
    race's STATEWIDE snapshot for an old, already-decided race (the
    source's own winner/advanced call, safe to treat as settled once no
    recount has surfaced after a couple weeks) -- it never touches
    individual county rows, which can stay stuck at partial pct_reporting
    forever even once the race itself is genuinely certified. Callers
    (routes_map.py's per-county "Votes Left" shading) use this as the
    authoritative signal to show ~0 votes left everywhere in a certified
    race, rather than trusting a stale per-county row as real evidence of
    outstanding votes.
    """
    snapshots = statewide_latest_snapshots(db, race_id)
    return bool(snapshots) and all(s.is_final for s in snapshots)


# ---------- Alaska Senate/House extended-absentee pct_reporting correction ----------
#
# Alaska's real live ENR feed flags U.S. Senator/U.S. Representative (never
# Governor) as getting a legally extended absentee-ballot count window
# (UOCAVA overseas/military ballots) that runs well past when Alaska's own
# precinct-reporting ratio reads ~100% -- confirmed live 2026-08-20 against
# elections.alaska.gov: the 2026 primary's real "final unofficial tally"
# isn't until August 28, ten days after election day, while the raw
# precinct-ratio field alone reads ~99.5% "done" days earlier. Originally
# built for routes_map.py's "expected votes left" display; moved/shared
# here 2026-08-22 after a real, confirmed regression: this module's own
# clinch decisions (is_top_n_clinched_from_snapshots, clinched_advancers_
# from_snapshots, clinched_leader_from_snapshots) were independently
# re-deriving pct_reporting from each snapshot's own raw (misleadingly high)
# field instead of this correction, which prematurely declared a 3rd-place
# Alaska Senate blanket-primary candidate (Daniel J. Sullivan Jr., ~2.4% of
# the vote) "clinched" for a top-4 spot against a real outstanding pool this
# correction put at ~12,000 votes, not the raw field's implied ~700 -- and
# had already written him onto the real GENERAL race roster via
# general_candidate_derivation.py's own math-clinch path. One shared
# correction, used everywhere a clinch decision is made, keeps the live
# badge and the roster-building decision from ever drifting apart again.
_AK_EXTENDED_ABSENTEE_STATE_FIPS = "02"
_AK_EXTENDED_ABSENTEE_OFFICE_TYPES = frozenset({OfficeType.SENATE, OfficeType.HOUSE})

_AK_OUTSTANDING_BALLOTS_CACHE_TTL_SECONDS = 5 * 60.0
_ak_outstanding_ballots_cache: int | None = None
_ak_outstanding_ballots_cache_at: float = 0.0


def _ak_outstanding_ballots() -> int | None:
    """Live, cached fetch of elections.alaska.gov's own real ballots-issued-
    vs-received table (see alaska_client.outstanding_ballots's own
    docstring) -- a real, live, continuously-updated authoritative signal
    for "how many real ballots genuinely haven't even been received yet."
    """
    global _ak_outstanding_ballots_cache, _ak_outstanding_ballots_cache_at
    now = time.monotonic()
    if now - _ak_outstanding_ballots_cache_at <= _AK_OUTSTANDING_BALLOTS_CACHE_TTL_SECONDS:
        return _ak_outstanding_ballots_cache
    try:
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(alaska_client.STATISTICS_URL, headers=alaska_client.HEADERS)
            resp.raise_for_status()
            html = resp.text
        _ak_outstanding_ballots_cache = alaska_client.outstanding_ballots(html, "2026 Primary")
    except httpx.HTTPError:
        # A transient fetch failure never clobbers a previously real,
        # successfully-fetched figure -- keep serving the last real value.
        pass
    _ak_outstanding_ballots_cache_at = now
    return _ak_outstanding_ballots_cache


def _ak_extended_absentee_expected_votes_left(
    db: Session, race: Race, total_votes_so_far: int, live_estimate: int | None
) -> int | None:
    """For Alaska's two real extended-absentee-count offices only: real
    ballots genuinely not yet received (see _ak_outstanding_ballots) plus
    whatever the live precinct-ratio estimate already accounts for. Falls
    back to the 2022 comparable-turnout baseline (netted against votes
    already counted) only when the live statistics page itself is
    unreachable and nothing was ever cached."""
    if race.office.state_fips != _AK_EXTENDED_ABSENTEE_STATE_FIPS:
        return None
    if race.office.type not in _AK_EXTENDED_ABSENTEE_OFFICE_TYPES:
        return None

    outstanding = _ak_outstanding_ballots()
    if outstanding is not None:
        netted = (live_estimate or 0) + outstanding
        if live_estimate is not None and netted <= live_estimate:
            return None
        return netted

    raw_projected = turnout_service.project_expected_turnout_for_race(db, race, year=2022)
    if raw_projected is None:
        return None
    netted = max(raw_projected - total_votes_so_far, 0)
    if live_estimate is not None and netted <= live_estimate:
        return None
    return netted


def _precinct_ratio_votes_left(
    snapshots: list[ResultSnapshot], is_final: bool, pct_reporting: float | None
) -> int | None:
    """Same formula as routes_map._precinct_ratio_votes_left -- duplicated
    here (a small, stable, pure formula, unlike the live-fetch logic above)
    so this module's own pct_reporting correction doesn't need to import
    from the API layer."""
    if is_final:
        return 0
    if not pct_reporting or pct_reporting <= 0:
        return None
    if pct_reporting >= 1.0:
        return 0
    total_votes = sum(s.votes for s in snapshots if s.votes is not None)
    if total_votes <= 0:
        return None
    return round(total_votes * (1 - pct_reporting) / pct_reporting)


def corrected_pct_reporting_for_clinch(
    db: Session, race: Race, snapshots: list[ResultSnapshot]
) -> float | None:
    """The pct_reporting a clinch decision for this race should actually
    use, instead of blindly trusting each snapshot's own raw field --
    corrected for Alaska's Senate/House real extended-absentee window (see
    block above) when it applies and actually has something to add,
    unchanged for every other race. Pass the result as clinched_leader_
    from_snapshots/clinched_advancers_from_snapshots/is_top_n_clinched_
    from_snapshots's own `pct_reporting=` override.
    """
    raw_pct_reporting = _clinch_pct_reporting(snapshots)
    if not snapshots:
        return raw_pct_reporting
    if raw_pct_reporting is None:
        return None                                              # a basis that cannot support a clinch (or no figure): nothing to correct
    if race.office.state_fips != _AK_EXTENDED_ABSENTEE_STATE_FIPS:
        return raw_pct_reporting
    if race.office.type not in _AK_EXTENDED_ABSENTEE_OFFICE_TYPES:
        return raw_pct_reporting
    is_final = all(s.is_final for s in snapshots)
    if is_final:
        return raw_pct_reporting
    total_votes_so_far = sum(s.votes for s in snapshots if s.votes is not None)
    if total_votes_so_far <= 0:
        return raw_pct_reporting
    precinct_ratio_left = _precinct_ratio_votes_left(snapshots, is_final, raw_pct_reporting)
    extended = _ak_extended_absentee_expected_votes_left(db, race, total_votes_so_far, precinct_ratio_left)
    if extended is None:
        return raw_pct_reporting
    expected_total = total_votes_so_far + extended
    if expected_total <= 0:
        return raw_pct_reporting
    return min(total_votes_so_far / expected_total, 1.0)


def clinched_from_snapshots(snapshots: list[ResultSnapshot]) -> bool:
    """DB-shaped convenience wrapper around is_mathematically_clinched --
    pulls votes + a single representative pct_reporting (every candidate's
    row shares the same provider-reported figure) out of a race's latest
    statewide snapshots."""
    if not snapshots:
        return False
    pct_reporting = _clinch_pct_reporting(snapshots)
    votes = [s.votes for s in snapshots if s.votes is not None]
    return is_mathematically_clinched(votes, pct_reporting)


def clinched_from_records(records, *, require_majority: bool = False, complete_source_progress: bool = False) -> bool:
    """Same decision as clinched_from_snapshots, but straight from a
    results provider's just-fetched records for one race (see
    live_updater.poll_once) -- each record only needs to duck-type
    RaceResultRecord (.candidate_external_id, .county_fips, .votes,
    .pct_reporting). Prefers each record's own county_fips-None (statewide)
    rows when present, else sums every county's rows per candidate into an
    effective statewide total -- works whether a provider emits one real
    statewide line (Alaska, Florida today) or only per-county breakdowns.

    require_majority: True for a first-round primary in a real
    majority-runoff state (see runoff_states.py) -- being unbeatable for
    1st place (plain plurality) isn't enough there; a real outright
    majority is required to avoid a real runoff (a real, confirmed
    regression this guards, 2026-08-22: South Carolina's real Aug 11 2026
    US Senate special Republican primary -- see live_updater.poll_once's
    own call site for the full story). See is_majority_clinched's own
    docstring for why these are mathematically identical for a genuine
    2-candidate field (an ordinary race, or a runoff race itself), and
    only actually differ once 3+ real candidates are involved.
    """
    statewide = [r for r in records if r.county_fips is None]
    source = statewide if statewide else records
    votes_by_candidate: dict[str, int] = {}
    for r in source:
        votes_by_candidate[r.candidate_external_id] = votes_by_candidate.get(r.candidate_external_id, 0) + (r.votes or 0)
    pct_reporting = _clinch_pct_reporting(source, complete_source_progress=complete_source_progress)
    votes = list(votes_by_candidate.values())
    if require_majority:
        return is_majority_clinched(votes, pct_reporting)
    return is_mathematically_clinched(votes, pct_reporting)


def is_top_n_clinched_from_records(records, n: int) -> bool:
    """Same aggregation as clinched_from_records, but the blanket-primary
    "whole top-N group simultaneously locked in" check (is_top_n_clinched)
    instead of a single-winner plurality/majority one -- there is no single
    clinched leader concept for one of these races at all, only a top-N
    group that advances regardless of vote share. Mirrors
    reconcile_status_from_sourced_results's own is_top_n_clinched_from_
    snapshots branch (see that function's docstring for the real gap both
    of these guard against) so a race whose live provider is still actively
    polling gets the exact same real-arithmetic top-N call the offline
    reconciliation sweep would eventually reach for it anyway, rather than
    only ever being called via that provider's own is_final flag.
    """
    statewide = [r for r in records if r.county_fips is None]
    source = statewide if statewide else records
    votes_by_candidate: dict[str, int] = {}
    for r in source:
        votes_by_candidate[r.candidate_external_id] = votes_by_candidate.get(r.candidate_external_id, 0) + (r.votes or 0)
    pct_reporting = _clinch_pct_reporting(source)
    return is_top_n_clinched(list(votes_by_candidate.values()), pct_reporting, n)


def clinched_leader_from_snapshots(
    snapshots: list[ResultSnapshot], *, require_majority: bool, pct_reporting: float | None = None
) -> Candidate | None:
    """The single Candidate mathematically guaranteed to win this race
    outright, straight from a race's latest statewide snapshots -- plurality
    (is_mathematically_clinched) by default, or a real guaranteed majority
    (is_majority_clinched) when require_majority is True (a majority-runoff
    state's first-round primary -- see runoff_states.py). None if not (yet)
    clinched by the applicable standard, or there's no real data to judge.

    Same DB-shaped convenience pattern as clinched_from_snapshots, but
    returns the actual winning Candidate rather than a bool -- shared by
    routes_map._round_summary (the live UI's own projection) and
    general_candidate_derivation.py (which candidate actually reaches the
    GENERAL roster), so both are provably judging the exact same real
    numbers by the exact same rule rather than two independently-drifting
    implementations.

    `pct_reporting`, when given, OVERRIDES each snapshot's own raw
    pct_reporting field -- pass routes_map._race_level_expected_votes_left's
    own corrected figure here for any race where the raw field
    understates real outstanding votes (confirmed live 2026-08-22: Alaska's
    Senate/House races carry a real ~10-day extended federal-absentee count
    window -- see routes_map._AK_EXTENDED_ABSENTEE_OFFICE_TYPES -- so their
    raw precinct-ratio field reads ~99% "done" while a real, separate pool
    of absentee ballots is still arriving; using that raw figure here
    prematurely declared a 3rd-place blanket-primary candidate with a mere
    ~1,750-vote cushion "clinched" for a top-4 spot against an outstanding
    pool the corrected figure put at ~12,000, not the ~700 the raw field
    implied). Left None (deriving from the snapshots themselves, as before)
    for every other race, where the raw field is already the best real
    signal available.
    """
    if not snapshots:
        return None
    if pct_reporting is None or _clinch_pct_reporting(snapshots) is None:
        pct_reporting = _clinch_pct_reporting(snapshots)
    votes = [s.votes for s in snapshots if s.votes is not None]
    clinched = (
        is_majority_clinched(votes, pct_reporting)
        if require_majority
        else is_mathematically_clinched(votes, pct_reporting)
    )
    if not clinched:
        return None
    real = [s for s in snapshots if s.votes is not None]
    leader = max(real, key=lambda s: s.votes)
    return leader.candidate


def clinched_advancers_from_snapshots(
    snapshots: list[ResultSnapshot], n: int, pct_reporting: float | None = None, *, lenient_progress: bool = False
) -> list[Candidate]:
    """Candidates individually guaranteed a top-N finish, straight from a
    race's latest statewide snapshots -- see top_n_clinched_indices for the
    exact per-candidate (not all-or-nothing) reasoning. Same shared-primitive
    role as clinched_leader_from_snapshots, for the blanket-primary/
    majority-runoff-top-two case.

    `pct_reporting` -- see clinched_leader_from_snapshots's identical
    parameter for why a caller with a better real corrected figure (e.g.
    Alaska's Senate/House extended-absentee correction) should pass it
    here instead of leaving this to re-derive the raw, understated one.
    """
    if not snapshots:
        return []
    if lenient_progress:
        pct_reporting = _majority_pct_reporting(snapshots)
    elif pct_reporting is None or _clinch_pct_reporting(snapshots) is None:
        pct_reporting = _clinch_pct_reporting(snapshots)
    real = [s for s in snapshots if s.votes is not None]
    votes = [s.votes for s in real]
    indices = top_n_clinched_indices(votes, pct_reporting, n)
    return [real[i].candidate for i in indices]


def is_top_n_clinched_from_snapshots(
    snapshots: list[ResultSnapshot], n: int, pct_reporting: float | None = None, *, lenient_progress: bool = False
) -> bool:
    """DB-shaped convenience wrapper around is_top_n_clinched -- true only
    when the ENTIRE top-N group is simultaneously locked in (see
    is_top_n_clinched's own docstring for why this differs from
    top_n_clinched_indices/clinched_advancers_from_snapshots, which are
    deliberately per-candidate so the live UI can show an individual
    candidate's own badge the moment their own spot clinches).

    Used where an all-or-nothing answer is what's actually needed instead
    -- e.g. general_candidate_derivation.py only ever adds a blanket
    primary's advancers to the GENERAL roster, or auto-creates a
    majority-runoff state's runoff race, once the whole top-N group is
    simultaneously certain, not one at a time, since a partial group could
    still have its membership change before the real race is fully
    decided.

    `pct_reporting` -- see clinched_leader_from_snapshots's identical
    parameter for why a caller with a better real corrected figure (e.g.
    Alaska's Senate/House extended-absentee correction) should pass it
    here instead of leaving this to re-derive the raw, understated one.
    """
    if not snapshots:
        return False
    if lenient_progress:                       # Louisiana's open primary: a source's progress estimate is enough to lock the top two when the gap to third dwarfs the vote still out
        pct_reporting = _majority_pct_reporting(snapshots)
    elif pct_reporting is None or _clinch_pct_reporting(snapshots) is None:
        pct_reporting = _clinch_pct_reporting(snapshots)
    votes = [s.votes for s in snapshots if s.votes is not None]
    return is_top_n_clinched(votes, pct_reporting, n)


def call_uncontested_legislative_races(db: Session) -> list[Race]:
    """Calls every state legislative general-election race whose ballot has no more candidates than seats (nobody can beat them), and flags their statewide result rows as the winners
    so the seat bar and map count them. Same rule reconcile_status_from_sourced_results applies to every other office -- that sweep skips the ~5,600 legislative races (it would run a
    snapshot query for each), so legislative seats get this cheap candidates-only pass instead. A race with a pending primary under the same office is left alone. Returns the races called."""
    races = (
        db.query(Race).join(Office, Race.office_id == Office.id)
        .options(joinedload(Race.office), joinedload(Race.candidates))
        .filter(Office.type.in_(STATE_LEGISLATIVE_OFFICE_TYPES), Race.election_type == ElectionType.GENERAL, Race.status != RaceStatus.CALLED)
        .all()
    )
    called = []
    for race in races:
        from app.services.georgia_results import active_candidates as current_candidates
        active = current_candidates(race)
        if not active or len(active) > (race.office.seats or 1):
            continue
        if ballot_unsettled(race) or any(r.election_type == ElectionType.PRIMARY and r.status != RaceStatus.CALLED for r in same_cycle_races(race)):
            continue
        db.flush()
        rows = statewide_latest_snapshots(db, race.id)
        winners = {c.id for c in active}
        for row in rows:
            row.winner = row.candidate_id in winners
        race.status = RaceStatus.CALLED
        race.call_basis = CallBasis.MATH_CLINCHED
        race.called_at = datetime.now(timezone.utc)
        called.append(race)
    if called:
        db.commit()
    return called


# A state legislative general whose count is long over, whose feed has stopped moving, and whose leader(s) cannot be caught is called from the arithmetic. These are the
# thresholds (owner's request, 2026-12-06: "several races clearly and obviously need to be called"); they are deliberately wide, never a close race.
LEGISLATIVE_CLEAR_MIN_AGE = timedelta(days=14)           # counting windows (late mail, curing) are over in every state by then
LEGISLATIVE_CLEAR_MIN_QUIET = timedelta(days=3)          # the feed's tally has not changed for this long
LEGISLATIVE_CLEAR_ESTIMATE_FLOOR = 0.30                  # a feed's "share counted" estimate below this is not trusted at all
LEGISLATIVE_CLEAR_ESTIMATE_MARGIN = 1.25                 # the gap must beat the feed's own estimate of the vote still out by this factor
LEGISLATIVE_CLEAR_MIN_SHARE = 0.30                       # with no usable estimate: the gap must be this share of the vote cast per seat
LEGISLATIVE_CLEAR_CLOSE_SHARE = 0.02                     # below this the gap is recount territory: never "obvious", whatever the feed's estimate says


def _as_utc(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def legislative_clear_winners(rows: list[ResultSnapshot], seats: int, election_date: date, now: datetime) -> list[int] | None:
    """The candidate ids that have won `seats` seats of a stale, long-finished legislative count by an unmistakable gap, or None when it is not that clear.

    Two independent ways to be unmistakable (either one, and only once the election is LEGISLATIVE_CLEAR_MIN_AGE old and the tally has been still for LEGISLATIVE_CLEAR_MIN_QUIET):
      1. the feed's own estimate of the share counted is usable (>= LEGISLATIVE_CLEAR_ESTIMATE_FLOOR), the gap between the last winner and the first loser is not within recount
         range (LEGISLATIVE_CLEAR_CLOSE_SHARE of the vote per seat) and exceeds the vote the feed itself says is still out, with a safety factor -- the trailing candidate could not catch up;
      2. whatever the estimate says, the gap is at least LEGISLATIVE_CLEAR_MIN_SHARE of the vote cast per seat (a landslide).
    A write-in line never takes a seat. Nothing here fabricates a number: every figure is a stored, sourced row."""
    counted = [r for r in rows if r.votes is not None]
    if not counted or seats < 1:
        return None
    if _as_utc(datetime.combine(election_date, datetime.min.time())) + LEGISLATIVE_CLEAR_MIN_AGE > now:
        return None
    stamped = [_as_utc(r.timestamp) for r in counted if r.timestamp is not None]
    if stamped and now - max(stamped) < LEGISLATIVE_CLEAR_MIN_QUIET:
        return None
    real = [r for r in counted if (r.candidate.name or "").strip().lower() not in ("write-in", "write-ins", "scattering", "scattered")] if all(r.candidate is not None for r in counted) else counted
    real.sort(key=lambda r: r.votes, reverse=True)
    if len(real) <= seats or real[seats - 1].votes <= 0:
        return None
    gap = real[seats - 1].votes - real[seats].votes
    total = sum(r.votes for r in counted)
    if gap <= 0 or total <= 0:
        return None
    progress = [r.pct_reporting for r in counted if r.pct_reporting is not None]
    share = min(progress) if progress else None
    gap_share = gap / (total / seats)
    by_estimate = bool(share is not None and share >= LEGISLATIVE_CLEAR_ESTIMATE_FLOOR and gap_share >= LEGISLATIVE_CLEAR_CLOSE_SHARE
                       and gap > estimated_outstanding_votes(total, min(share, 0.999)) * LEGISLATIVE_CLEAR_ESTIMATE_MARGIN)
    landslide = gap_share >= LEGISLATIVE_CLEAR_MIN_SHARE
    if not (by_estimate or landslide):
        return None
    return [r.candidate_id for r in real[:seats]]


_LAST_CLEAR_SWEEP: list = [None]
LEGISLATIVE_CLEAR_SWEEP_EVERY = timedelta(minutes=10)


def call_clear_legislative_races(db: Session, now: datetime | None = None, force: bool = False) -> list[Race]:
    """Calls the state legislative general-election races that are plainly decided (see legislative_clear_winners), flags their winners on the statewide rows so the seat bar and map
    count them, and returns the races called. Cheap enough to run every legislative cycle: it does the work at most every LEGISLATIVE_CLEAR_SWEEP_EVERY unless `force`."""
    now = now or datetime.now(timezone.utc)
    last = _LAST_CLEAR_SWEEP[0]
    if not force and last is not None and now - last < LEGISLATIVE_CLEAR_SWEEP_EVERY:
        return []
    _LAST_CLEAR_SWEEP[0] = now
    cutoff = (now - LEGISLATIVE_CLEAR_MIN_AGE).date()
    races = (
        db.query(Race).join(Office, Race.office_id == Office.id)
        .options(joinedload(Race.office), joinedload(Race.candidates))
        .filter(Office.type.in_(STATE_LEGISLATIVE_OFFICE_TYPES), Race.election_type == ElectionType.GENERAL, Race.status == RaceStatus.LIVE, Race.election_date <= cutoff)
        .all()
    )
    called = []
    for race in races:
        if ballot_unsettled(race) or any(r.election_type == ElectionType.PRIMARY and r.status != RaceStatus.CALLED for r in same_cycle_races(race)):
            continue
        rows = statewide_latest_snapshots(db, race.id)
        winners = legislative_clear_winners(rows, race.office.seats or 1, race.election_date, now)
        if not winners:
            continue
        for row in rows:
            row.winner = row.candidate_id in winners
        race.status = RaceStatus.CALLED
        race.call_basis = CallBasis.MATH_CLINCHED
        race.called_at = now
        called.append(race)
    if called:
        db.commit()
    return called


def _goes_to_runoff(race: Race, latest: list[ResultSnapshot]) -> bool:
    """A November first round nobody won outright: its figures can be final while the office is still to be decided (Louisiana's 2026 U.S. House open
    primary, Georgia's and Mississippi's majority rules)."""
    if race.is_runoff or race.office.state is None or any(s.winner for s in latest):
        return False
    if runoff_states.general_runoff_date(race.office.state.abbr, race.office.type, race.election_date) is None:
        return False
    votes = [s.votes or 0 for s in latest]
    return max(votes, default=0) * 2 <= sum(votes)


def reconcile_status_from_sourced_results(db: Session, race: Race) -> tuple[RaceStatus, CallBasis | None] | None:
    """Brings Race.status/call_basis in line with statewide ResultSnapshot
    data that's ALREADY sitting in the DB, for a race whose status never
    got updated because no configured live results provider covers it.

    Real, confirmed gap this closes (2026-08-22): live_updater.poll_once is
    the ONLY place Race.status/call_basis ever change, and it only runs
    that logic when a provider returns fresh matched records for that
    specific race THIS poll. A race whose results were instead loaded once
    via a non-live path (e.g. ingestion/load_civicapi.py's historical/
    reference pull) can carry real is_final=True statewide snapshots --
    Oregon's 2026 primaries, confirmed live: real, sourced winner flags,
    is_final=True, months-old election dates -- forever, while Race.status
    stays stuck at its initial UPCOMING, because Oregon has no entry in
    ingestion/clarity_elections.csv or any other configured provider (see
    results_provider.get_results_provider) and so is never polled at all.
    A stuck UPCOMING status is more than cosmetic: it's what the national
    map itself reads to decide gray/neutral vs. called-party-color styling
    (see CLAUDE.md's Application Flow), so a genuinely decided race stayed
    shown as if it hadn't happened yet.

    Mirrors poll_once's own status-transition rule exactly, just judged
    against already-stored data instead of a fresh fetch -- never
    fabricates a call the source/arithmetic doesn't already support.
    Returns the new (status, call_basis) if this changed anything, else
    None. Never touches an already-CALLED race (matching poll_once's own
    `Race.status != RaceStatus.CALLED` polling-eligibility filter, so a
    call already made can never be silently relabeled here either).
    """
    if race.status == RaceStatus.CALLED:
        return None
    if race.office.state_fips in LOCAL_PLACE_FIPS:
        return None                              # city races are called by city_elections.decide alone
    if race.office.type == OfficeType.HYPOTHETICAL_MARGIN:
        # Margin Maps' own already-modeled scenario, not a real election --
        # its snapshots always carry is_final=True/pct_reporting=1.0 as a
        # modeling convention (see margin_scenario_service.py), never a
        # real call to make. Every other real-vs-modeled distinction in
        # this app (routes_map.py's is_modeled_scenario flag, the national
        # map's own state-status query, general_candidate_derivation's
        # _DERIVABLE_OFFICE_TYPES) already excludes this office type the
        # same way.
        return None

    # A genuinely uncontested race (exactly one real, non-withdrawn
    # candidate) is decided the instant we know it's uncontested, whether
    # or not any vote-count data was ever sourced for it at all, and
    # regardless of whether its own polls have even opened yet -- there's
    # no real opponent who could ever catch up, so requiring vote data
    # first (the branches below) would leave it stuck at LIVE forever, and
    # waiting for poll close would leave it stuck at UPCOMING (reading as
    # undecided on the map) for no real reason. Real, confirmed gap this
    # closes (2026-08-22): Tennessee's real Bill Hagerty (Senate REP,
    # unopposed) and Virginia's real Mark Warner (Senate DEM, unopposed)
    # primaries -- both weeks past their real Aug 2026 primary dates with
    # ZERO statewide snapshots ever sourced (an uncontested race often
    # just isn't worth a source reporting vote totals for at all) -- same
    # real gap already fixed once for Wyoming's uncontested Governor
    # Democratic primary (Kenneth Casner) via a live provider's own data;
    # this covers the states with no live provider AND no vote data at
    # all. Checked before the snapshot-dependent branches below, not after,
    # so it fires even with zero real ResultSnapshot rows to work from.
    # User-directed standing rule (2026-09-02): a real, previous version of
    # this gated on poll close having actually passed, deliberately never
    # calling early even though "the only name on the ballot wins" is true
    # the moment filing closes -- that gate is intentionally gone now, so
    # an uncontested race projects as decided instantly rather than
    # waiting on an election day that can't actually change its outcome.
    from app.services.georgia_results import active_candidates as current_candidates
    active_candidates = current_candidates(race)
    if len(active_candidates) == 1 and ballot_unsettled(race):
        return None
    if len(active_candidates) == 1:
        # A GENERAL race showing only one candidate can be a real, permanent
        # fact (the other major party fielded nobody at all) OR just a
        # temporary derivation gap (general_candidate_derivation.py only
        # upserts a party's nominee onto the GENERAL race once THAT party's
        # own primary is actually decided -- see its own docstring). Real,
        # confirmed bug this guards against (2026-09-10, Rhode Island's 2026
        # Governor general): the REP primary (Guckian vs. Pelino) was still
        # LIVE while the DEM primary had already produced a real winner
        # (Foulkes), so the GENERAL race genuinely only had one real
        # Candidate row at that moment -- this branch, run unconditionally
        # by every server boot's startup reconciliation sweep, incorrectly
        # called the whole GENERAL race for Foulkes on the spot, as if
        # Guckian/Pelino's own still-undecided primary didn't exist. Never
        # calls a GENERAL race "uncontested" while a sibling PRIMARY race
        # under the same office is still real and not yet CALLED -- once
        # every sibling primary is either CALLED or doesn't exist at all,
        # this office's real candidate count is settled, and a lone
        # candidate at that point is a genuine, real uncontested general.
        if race.election_type == ElectionType.GENERAL:
            pending_sibling_primaries = [
                r for r in same_cycle_races(race)
                if r.election_type == ElectionType.PRIMARY and r.status != RaceStatus.CALLED
            ]
            if pending_sibling_primaries:
                return None
        race.status = RaceStatus.CALLED
        race.call_basis = CallBasis.MATH_CLINCHED
        race.called_at = datetime.now(timezone.utc)
        return RaceStatus.CALLED, CallBasis.MATH_CLINCHED

    latest = statewide_latest_snapshots(db, race.id)
    if not latest:
        return None
    if race.office.type == OfficeType.BALLOT_MEASURE:
        from app.services.ballot_measure_calls import decide
        decision = decide(race, latest)
        if decision is None:
            return None
        for row in latest:
            row.winner = row.candidate_id == decision.candidate_id
        race.status = RaceStatus.CALLED
        race.call_basis = decision.basis
        race.called_at = max(s.timestamp for s in latest)
        return race.status, race.call_basis
    if all(s.is_final for s in latest) and not _goes_to_runoff(race, latest):
        new_status, call_basis = RaceStatus.CALLED, CallBasis.PROVIDER_FINAL
    else:
        # A genuine nonpartisan blanket/jungle primary (Race.party is None
        # -- see routes_map._is_blanket_primary's identical detection) is
        # never decided by a single-winner plurality/majority check: there
        # is no "50%+" or "ahead of everyone else" winner, only a top-N
        # group that advances regardless of vote share. Checked first,
        # before clinched_leader_from_snapshots below (which would never
        # fire for one of these races anyway -- there's no single clinched
        # leader concept here at all). Real, confirmed gap this closes
        # (2026-08-26): nine of California's real 2026 House primaries sat
        # stuck at LIVE for months after their own June 2 election, with
        # finalize_stale_primaries.py's own is_final flip only ever
        # touching the two real advancing candidates' snapshots (never the
        # non-advancing ones', which stay is_final=False forever) -- so
        # the all-or-nothing all(s.is_final...) check above could never
        # pass, and this function had no other path that understood "top 2
        # advance" as a real, callable resolution at all.
        is_blanket_primary = (
            race.election_type == ElectionType.PRIMARY
            and race.party is None
            and len(race.candidates) > 1
        )
        advance_n = (
            blanket_primary_states.advance_count(race.office.state.abbr)
            if is_blanket_primary and race.office.state is not None
            else None
        )
        # Two independent ways a blanket primary's top-N can be decided:
        # (a) the source's own original call, realized asynchronously --
        # finalize_stale_primaries.py already flips is_final=True on
        # exactly the real winner/advanced rows for an old, no-longer-
        # live-polled race (the non-advancing rows never get is_final, by
        # design -- see that script's own docstring -- so this checks "at
        # least N of them," not "all of them"), or (b) this app's own
        # fresh math-clinch, for a still-actively-polled blanket primary
        # whose provider hasn't (yet, or ever) emitted is_final itself.
        # Deliberately NOT re-deriving (a) from is_top_n_clinched_from_
        # snapshots's own vote/pct_reporting math -- a months-stale
        # snapshot's own pct_reporting (e.g. 75% from the last live poll
        # before a provider stopped updating) understates how complete a
        # long-since-certified count really is, so that arithmetic alone
        # can never clinch a race this far past its real election date;
        # the source's own already-recorded is_final flags are the correct
        # signal there, not a fresh (and, on stale data, wrong) computation.
        finalized_advancers = sum(1 for s in latest if s.is_final)
        if advance_n is not None and finalized_advancers >= advance_n:
            new_status, call_basis = RaceStatus.CALLED, CallBasis.PROVIDER_FINAL
        elif advance_n is not None and is_top_n_clinched_from_snapshots(latest, advance_n):
            new_status, call_basis = RaceStatus.CALLED, CallBasis.MATH_CLINCHED
        else:
            requires_majority = (
                race.election_type == ElectionType.PRIMARY
                and not race.is_runoff
                and race.party is not None
                and race.office.state is not None
                and runoff_states.requires_runoff_majority(race.office.state.abbr)
            ) or (
                not race.is_runoff and race.office.state is not None
                and runoff_states.general_runoff_date(race.office.state.abbr, race.office.type, race.election_date) is not None
            )
            if clinched_leader_from_snapshots(latest, require_majority=requires_majority) is not None:
                new_status, call_basis = RaceStatus.CALLED, CallBasis.MATH_CLINCHED
            else:
                new_status, call_basis = RaceStatus.LIVE, None
    if new_status == race.status:
        return None
    race.status = new_status
    race.call_basis = call_basis
    if new_status == RaceStatus.CALLED:
        # Backfilling a real historical call -- dated to the real data's own
        # timestamp, never "now" (which would misrepresent a May primary as
        # having just been called in August).
        race.called_at = max(s.timestamp for s in latest)
    return new_status, call_basis


def run_full_status_reconciliation_sweep(session_factory) -> int:
    """Opens and closes its own DB session and reconciles Race.status for
    every non-CALLED race against its own already-stored statewide results
    -- see reconcile_status_from_sourced_results's own docstring for the
    real gap this closes. Shared by the manual CLI
    (ingestion/reconcile_stale_race_status.py, which also prints per-race
    detail) and app/main.py's own once-per-boot startup catch-up (same
    convention as general_candidate_derivation.run_full_sweep -- run before
    that sweep, since general-roster derivation's own math-clinch fallback
    skips a race still sitting at UPCOMING). Returns how many races it
    touched. `session_factory` is a zero-arg callable returning a new
    Session (this app's own SessionLocal)."""
    db = session_factory()
    try:
        # office and candidates eager-loaded: reconcile_status_from_sourced_
        # results reads race.office.type/state_fips and race.candidates for
        # EVERY non-CALLED race here -- against a remote DB, doing that as a
        # lazy per-race load turns one sweep into thousands of sequential
        # round trips. Real, confirmed regression this fixes (2026-09-02):
        # the instant-uncontested check (see that function's own docstring)
        # now runs for every non-CALLED race nationwide instead of only
        # ones already past their own poll close, which made this sweep's
        # pre-existing lack of eager-loading a real, severe slowdown for
        # the first time (previously masked by the smaller subset of races
        # that ever reached the candidate-count check at all).
        races = (
            db.query(Race)
            .options(joinedload(Race.office), joinedload(Race.candidates))
            .filter(Race.status != RaceStatus.CALLED, ~Race.office.has(Office.type.in_(STATE_LEGISLATIVE_OFFICE_TYPES)))
            .all()
        )
        touched = sum(1 for race in races if reconcile_status_from_sourced_results(db, race) is not None)
        db.commit()
        return touched
    finally:
        db.close()
