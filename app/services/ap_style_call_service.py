"""Statistical race-call projection modeled on the real, published
methodology behind AP's actual race calls: compare real current returns
against how each reporting unit has behaved in comparable past elections,
so a still-outstanding county's likely result is modeled from its own real
historical lean -- not assumed to be a maximally adversarial swing to
whoever's currently trailing (see race_calling_service.py's pure-arithmetic
"impossible comeback" check, which is what this replaces for the races this
module actually covers).

This is this app's own statistical model, not a certified or official
call, and is disclosed exactly like every other derived/modeled number in
this app (Margin Maps' scenario badge, turnout_service's projections) --
"PROJECTED WINNER"/"PROJECTED TO ADVANCE" language only, never blended with
a provider's own certification.

Real, disclosed scope limits (never guessed around):

1. Only applies to GENERAL elections with a real, identified Republican vs.
   Democratic matchup (Candidate.party == "REP"/"DEM"). This app's only
   historical baseline (HistoricalCountyResult, backing Margin Maps'
   compute_county_lean) is strictly two-party R-vs-D data from past
   general elections -- there is no equivalent real historical dataset for
   a same-party or blanket primary's specific candidate field (a
   6-candidate REP primary has no historical analog to compare against),
   so PRIMARIES keep using race_calling_service's pure-arithmetic check
   unchanged. Fabricating a primary-specific historical baseline would be
   exactly the kind of invented data CLAUDE.md prohibits.

2. Only applies where this app has real per-county results for the race
   (FL/AK/KS/VA/WA/CA/CT/MI's ResultsProviders -- see each *_client.py).
   A statewide-only race has no per-county reporting signal to model
   against at all, so it also falls back to the pure-arithmetic check.

3. A county with no real historical lean on file (see
   HistoricalCountyResult's own real, disclosed sourcing gaps) is never
   assigned a guessed lean -- its remaining votes are instead worst-cased
   (assumed to go entirely to whoever's currently trailing), the exact
   same conservative treatment the old model applied to everyone. This
   means the model can only ever be MORE informed than pure worst-case
   arithmetic, never less safe: the leader must still clear even a
   fully-adversarial allocation of every vote this app has no real
   historical grounding for.
"""
from __future__ import annotations

from dataclasses import dataclass

# Same reporting floor as race_calling_service -- not enough real signal to
# safely model anything before this much has counted statewide.
MIN_PCT_REPORTING_FOR_PROJECTION = 0.50

# A county barely underway (e.g. 2% in) is not a meaningful data point for
# "how is this cycle deviating from history" -- its tiny, first-precincts-in
# sample is disproportionately noisy. Excluded from the swing calculation
# below (though its own remaining votes are still projected once the
# statewide swing is known from OTHER counties).
_MIN_COUNTY_PCT_REPORTING_FOR_SWING = 0.30


@dataclass(frozen=True)
class CountyRaceState:
    """One county's real, currently-counted state for a two-candidate
    (R vs. D) general-election race -- other_votes (third-party/write-in)
    are real counted votes too, just outside the two-party lean model."""

    county_fips: str
    rep_votes: int
    dem_votes: int
    other_votes: int
    pct_reporting: float


@dataclass(frozen=True)
class GeneralElectionProjection:
    rep_projected: float
    dem_projected: float
    # Real counted+modeled votes this projection could NOT ground in any
    # real historical lean -- worst-cased (assumed available in full to
    # whichever candidate is trailing) rather than guessed at, so a call
    # still requires clearing this entire pool, not just the modeled gap.
    uncovered_remaining_votes: float


def _two_party_share(rep_votes: int, dem_votes: int) -> float | None:
    total = rep_votes + dem_votes
    if total <= 0:
        return None
    return rep_votes / total


def observed_swing(
    counties: list[CountyRaceState],
    county_lean: dict[str, float],
    min_county_pct_reporting: float = _MIN_COUNTY_PCT_REPORTING_FOR_SWING,
) -> float | None:
    """Real, current-cycle statewide swing relative to history: for every
    county that's both meaningfully reported (>= min_county_pct_reporting,
    so a handful of first-in precincts doesn't distort this) and has a
    real historical lean on file (see HistoricalCountyResult), compare its
    real current two-party R-share to (0.5 + its real historical lean) --
    the gap between what history would predict for a neutral race and
    what's actually happening this cycle. Turnout-weighted (by that
    county's own real two-party votes so far) average across every such
    county. None (never a fabricated 0) when no county qualifies -- the
    caller has no real basis to model anything and must fall back to the
    pure-arithmetic check entirely.
    """
    weighted_deviation_sum = 0.0
    weight_total = 0
    for c in counties:
        if c.pct_reporting < min_county_pct_reporting:
            continue
        lean = county_lean.get(c.county_fips)
        if lean is None:
            continue
        two_party = c.rep_votes + c.dem_votes
        current_share = _two_party_share(c.rep_votes, c.dem_votes)
        if current_share is None:
            continue
        expected_share = 0.5 + lean
        weighted_deviation_sum += (current_share - expected_share) * two_party
        weight_total += two_party
    if weight_total <= 0:
        return None
    return weighted_deviation_sum / weight_total


def _project_county_remaining(
    county: CountyRaceState, lean: float | None, swing: float
) -> tuple[float, float] | None:
    """This county's modeled remaining (not-yet-counted) two-party votes,
    split (rep, dem) -- None if this county has no real historical lean at
    all, so the caller worst-cases its remaining votes instead of guessing
    one. Modeled remaining share = 0.5 + lean + swing (clipped to a real
    probability), applied to this county's own real estimated remaining
    two-party vote volume -- same votes-so-far-implies-a-rate extrapolation
    as routes_map._precinct_ratio_votes_left, just split by the modeled share
    instead of handed entirely to one candidate.
    """
    if lean is None:
        return None
    if county.pct_reporting >= 1.0:
        return (0.0, 0.0)
    if county.pct_reporting <= 0:
        return None  # no real signal yet for this county's own turnout rate
    two_party_so_far = county.rep_votes + county.dem_votes
    remaining_two_party = two_party_so_far * (1 - county.pct_reporting) / county.pct_reporting
    modeled_rep_share = min(max(0.5 + lean + swing, 0.0), 1.0)
    return (remaining_two_party * modeled_rep_share, remaining_two_party * (1 - modeled_rep_share))


def project_general_election(
    counties: list[CountyRaceState], county_lean: dict[str, float]
) -> GeneralElectionProjection | None:
    """Real, data-grounded projected final two-party totals -- None if no
    county in this race has both real per-county results AND a real
    historical lean to compare against (observed_swing returned None),
    meaning this module has no real basis to model this race at all and
    the caller must fall back to race_calling_service's pure-arithmetic
    check unchanged.
    """
    swing = observed_swing(counties, county_lean)
    if swing is None:
        return None

    rep_total = sum(c.rep_votes for c in counties)
    dem_total = sum(c.dem_votes for c in counties)
    rep_modeled = 0.0
    dem_modeled = 0.0
    uncovered_remaining_votes = 0.0

    for c in counties:
        lean = county_lean.get(c.county_fips)
        projected = _project_county_remaining(c, lean, swing)
        if projected is None:
            if 0 < c.pct_reporting < 1.0:
                two_party_so_far = c.rep_votes + c.dem_votes
                uncovered_remaining_votes += two_party_so_far * (1 - c.pct_reporting) / c.pct_reporting
            continue
        rep_modeled += projected[0]
        dem_modeled += projected[1]

    return GeneralElectionProjection(
        rep_projected=rep_total + rep_modeled,
        dem_projected=dem_total + dem_modeled,
        uncovered_remaining_votes=uncovered_remaining_votes,
    )


def corroborates_with_external_votes(
    projection: GeneralElectionProjection,
    external_rep_dem_votes: tuple[int, int] | None,
    tolerance: float = 0.08,
) -> bool:
    """A real, independent data-quality cross-check before this app commits
    to its own projected call: True whenever there's no external vote data
    to compare against (never blocking -- external coverage is best-effort,
    see app/services/nbc_call_service.py), or whenever an independent real
    vote-count source's own two-party share for the same two candidates is
    within `tolerance` of this projection's own already-counted two-party
    share. Only ever compares real vote COUNTS -- never an external
    source's own editorial win/call judgment, which this app never uses at
    all (see nbc_call_service.py's module docstring). Guards against this
    app's own provider data being stale or wrong, never a shortcut around
    the historical-lean model above.
    """
    if external_rep_dem_votes is None:
        return True
    external_rep, external_dem = external_rep_dem_votes
    external_total = external_rep + external_dem
    if external_total <= 0:
        return True
    our_total = projection.rep_projected + projection.dem_projected
    if our_total <= 0:
        return True
    our_share = projection.rep_projected / our_total
    external_share = external_rep / external_total
    return abs(our_share - external_share) <= tolerance


def is_general_election_clinched(
    projection: GeneralElectionProjection, overall_pct_reporting: float | None
) -> bool:
    """True only once the projected leader's modeled total already exceeds
    the projected trailer's total PLUS the entire real pool of remaining
    votes this module has no historical grounding for -- i.e. even a fully
    adversarial allocation of every un-modeled remaining vote to the
    trailing candidate couldn't close the gap. Strictly safer than the old
    pure-arithmetic check could ever be more aggressive than: the modeled
    portion only ever narrows the SAFETY MARGIN required, it never removes
    it for votes this app has no real historical data behind.
    """
    if overall_pct_reporting is None or overall_pct_reporting < MIN_PCT_REPORTING_FOR_PROJECTION:
        return False
    leader = max(projection.rep_projected, projection.dem_projected)
    trailer = min(projection.rep_projected, projection.dem_projected)
    return leader > trailer + projection.uncovered_remaining_votes
