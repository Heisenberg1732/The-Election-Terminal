"""Computes the two Margin Map hypothetical scenarios ("Hypothetical
Republican Victory" / "Hypothetical Democratic Victory", each a generic-R-
vs-generic-D race decided by exactly 51%-49%) from real historical county
election data (see HistoricalCountyResult / ingestion/
load_historical_county_results.py).

This is the first *synthetic/derived* numeric data in the app — everywhere
it surfaces (Office.description, the frontend results panel) it must be
labeled as a model, never confusable with a real result. The computation
itself never invents a number for a county that lacks real source data: a
county missing from the output dict of compute_state_scenario simply gets
no ResultSnapshot row written by the ingestion driver, rendering as the
existing "no data" gray rather than a guessed figure.

Methodology, in order:

1. County lean (compute_county_lean): for each of the three office-type
   groups (President/Senate/Governor), average that group's per-election
   deviation of the county's real two-party R-share from that same
   election's real statewide two-party R-share. A county's overall lean is
   the simple average of the (up to 3) group-level numbers that have data —
   so a state with 8 Senate elections since 2000 doesn't out-vote the
   presidential signal purely by having more data points; each office type
   is one equally-weighted "vote" on the county's lean regardless of how
   many individual elections back it.

2. Turnout baseline (compute_turnout_baseline): 2024 presidential two-party
   turnout only, never an average across decades/office-types blending
   incomparable electorate sizes (presidential turnout runs 1.5-3x an
   off-year race; 24 years of population drift makes old raw vote counts
   non-comparable). This is what answers "what would it realistically take
   TODAY."

3. Calibration (calibrate_scenario): a uniform (partisan) swing — the same
   technique behind "Uniform National Swing" psephology and most simple US
   swing models: every county's raw share (target + lean) is shifted by the
   same constant so the turnout-weighted statewide average lands exactly on
   the target (0.51 or 0.49), preserving each county's relative lean. Done
   in logit space via bisection (monotonic, guaranteed convergence) rather
   than linear-shift-and-clip, so counties near the historical extremes
   don't get stuck at a hard boundary before calibration finishes.
"""
from __future__ import annotations

import math
from collections import defaultdict

from sqlalchemy.orm import Session

from app.models.election import HistoricalCountyResult, HistoricalOfficeType

# Target Republican two-party share for each scenario — the Democratic
# share is always 1 minus this, so "51%" and "49%" are the same number
# viewed from each party's side, never independently tunable.
SCENARIOS = {"GOP_51": 0.51, "DEM_51": 0.49}

# Realistic-bounds clip applied to the final calibrated share — a safety
# rail, not expected to bind in practice for a 51/49 target (see module
# docstring point 3); logit-space calibration avoids the boundary
# pathologies a naive linear approach would hit for a strongly-lean state.
_MIN_SHARE = 0.02
_MAX_SHARE = 0.98
# A tighter clip used only to keep logit() finite when building each
# county's raw pre-calibration share — not the realistic-bounds clip above.
_LOGIT_SAFE_MIN = 0.001
_LOGIT_SAFE_MAX = 0.999

_CALIBRATION_TOLERANCE = 0.0005  # on the turnout-weighted statewide average
_MAX_BISECTION_ITERATIONS = 60  # each halves the search interval; ~60 is far more than needed to clear the tolerance above


def _two_party_share(rep: int | None, dem: int | None) -> float | None:
    """Republican share of the two-party (R+D) vote, or None if there's no
    genuine two-party contest to measure (uncontested, third-party-only, or
    missing data) — such an election is excluded from the lean calculation
    entirely rather than treated as a 0 or a tie."""
    if rep is None or dem is None:
        return None
    total = rep + dem
    if total <= 0:
        return None
    return rep / total


def fetch_historical_rows(db: Session, state_fips: str) -> list[HistoricalCountyResult]:
    return (
        db.query(HistoricalCountyResult)
        .filter(HistoricalCountyResult.state_fips == state_fips)
        .all()
    )


def compute_county_lean(rows: list[HistoricalCountyResult]) -> dict[str, float]:
    """See module docstring point 1. Pure function over a list of
    HistoricalCountyResult-like objects (no DB access) — unit-testable with
    plain in-memory instances, same style as tests/test_calendar_service.py.
    """
    # office_type -> (year, race_label) -> list of rows in that single election
    elections: dict[HistoricalOfficeType, dict[tuple[int, str], list[HistoricalCountyResult]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for row in rows:
        elections[row.office_type][(row.year, row.race_label)].append(row)

    # office_type -> county_fips -> list of per-election deviations
    deviations: dict[HistoricalOfficeType, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))

    for office_type, by_election in elections.items():
        for election_rows in by_election.values():
            state_rep = sum((r.rep_votes or 0) for r in election_rows)
            state_dem = sum((r.dem_votes or 0) for r in election_rows)
            state_share = _two_party_share(state_rep, state_dem)
            if state_share is None:
                continue
            for row in election_rows:
                if row.county_fips is None:
                    continue
                county_share = _two_party_share(row.rep_votes, row.dem_votes)
                if county_share is None:
                    continue
                deviations[office_type][row.county_fips].append(county_share - state_share)

    # county_fips -> list of group-level average deviations (one per office
    # type that had usable data for this county)
    group_averages: dict[str, list[float]] = defaultdict(list)
    for by_county in deviations.values():
        for county_fips, devs in by_county.items():
            group_averages[county_fips].append(sum(devs) / len(devs))

    return {fips: sum(group_avgs) / len(group_avgs) for fips, group_avgs in group_averages.items()}


def compute_turnout_baseline(rows: list[HistoricalCountyResult]) -> dict[str, int]:
    """See module docstring point 2 — 2024 presidential two-party turnout
    only. A county absent from this dict (no 2024 President row) is
    excluded from every scenario, not defaulted to some other year."""
    baseline: dict[str, int] = {}
    for row in rows:
        if row.office_type != HistoricalOfficeType.PRESIDENT or row.year != 2024:
            continue
        if row.county_fips is None:
            continue
        total = (row.rep_votes or 0) + (row.dem_votes or 0)
        if total <= 0:
            continue
        baseline[row.county_fips] = total
    return baseline


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def _logit(p: float) -> float:
    return math.log(p / (1.0 - p))


def calibrate_scenario(
    county_lean: dict[str, float], turnout: dict[str, int], target_share: float
) -> dict[str, float]:
    """See module docstring point 3. Returns county_fips -> final calibrated
    Republican share, for exactly the counties present in BOTH inputs (a
    county needs a real lean AND a real 2024 turnout baseline to be
    included at all — see module docstring's no-fabrication note).
    """
    county_fips_list = [f for f in county_lean if f in turnout]
    if not county_fips_list:
        return {}

    base_logits: dict[str, float] = {}
    for fips in county_fips_list:
        raw_share = target_share + county_lean[fips]
        raw_share = min(max(raw_share, _LOGIT_SAFE_MIN), _LOGIT_SAFE_MAX)
        base_logits[fips] = _logit(raw_share)

    total_turnout = sum(turnout[f] for f in county_fips_list)

    def weighted_avg_share(delta: float) -> float:
        return sum(turnout[f] * _sigmoid(base_logits[f] + delta) for f in county_fips_list) / total_turnout

    # weighted_avg_share is strictly increasing in delta (sigmoid is
    # monotonic), so bisection is guaranteed to converge — no heuristic
    # step-size tuning, unlike a fixed-iteration linear nudge. Always runs
    # the full iteration count rather than an early-exit-on-tolerance: the
    # interval shrinks to ~30/2^60 either way (far tighter than
    # _CALIBRATION_TOLERANCE could ever require), and an early exit would
    # have to return the midpoint *last evaluated against the tolerance
    # check*, not a freshly-recomputed (lo+hi)/2 — lo/hi have already moved
    # by the time that recomputation happens, silently reintroducing up to
    # half the (still-wide) current interval's worth of error.
    lo, hi = -15.0, 15.0
    for _ in range(_MAX_BISECTION_ITERATIONS):
        mid = (lo + hi) / 2
        if weighted_avg_share(mid) < target_share:
            lo = mid
        else:
            hi = mid
    delta = (lo + hi) / 2

    return {
        fips: min(max(_sigmoid(base_logits[fips] + delta), _MIN_SHARE), _MAX_SHARE)
        for fips in county_fips_list
    }


def build_vote_counts(shares: dict[str, float], turnout: dict[str, int]) -> dict[str, tuple[int, int]]:
    """county_fips -> (rep_votes, dem_votes), whole numbers derived from the
    calibrated share and the same turnout baseline used to calibrate it."""
    counts: dict[str, tuple[int, int]] = {}
    for fips, share in shares.items():
        total = turnout[fips]
        rep = round(total * share)
        dem = total - rep
        counts[fips] = (rep, dem)
    return counts


def compute_state_scenario(
    db: Session, state_fips: str, target_share: float
) -> dict[str, tuple[int, int]] | None:
    """Orchestrates fetch + the pure functions above for one state and one
    scenario's target Republican share. Returns county_fips -> (rep_votes,
    dem_votes), or None if this state has no counties with both a computed
    lean and a 2024 turnout baseline (nothing to build a scenario from yet —
    the ingestion driver should skip the state entirely in that case rather
    than writing an empty/fabricated race).
    """
    rows = fetch_historical_rows(db, state_fips)
    lean = compute_county_lean(rows)
    turnout = compute_turnout_baseline(rows)
    shares = calibrate_scenario(lean, turnout, target_share)
    if not shares:
        return None
    return build_vote_counts(shares, turnout)
