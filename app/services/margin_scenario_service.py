"""The published Margin Map uses compute_close_state_scenario: a fixed-turnout
odds shift calibrated to a 51/49 two-party result within half a vote. County
historical differences are retained; missing geography is not fabricated.
The original lever calculator, compute_state_scenario, remains available for
compatibility. Its legacy methodology and limitations are documented below.

Legacy model: computes the two hypothetical scenarios ("Hypothetical
Republican Victory" / "Hypothetical Democratic Victory", each a generic-R-
vs-generic-D race decided by exactly 51%-49% -- the WORST CASE, most
fragile version of that party's own win, never a bigger real margin --
see step 3b) from real historical county election data (see
HistoricalCountyResult / ingestion/load_historical_county_results.py) and
real county voter-registration data (see CountyVoterRegistration /
ingestion/load_county_voter_registration.py).

This is the first *synthetic/derived* numeric data in the app — everywhere
it surfaces (Office.description, the frontend results panel, the county
tooltip) it must be labeled as a model, never confusable with a real
result. The computation itself never invents a number for a county that
lacks real source data: a county missing from compute_state_scenario's
output simply gets no ResultSnapshot row written by the ingestion driver
(rendering as the existing "no data" gray). Every genuinely estimated
figure below (turnout, and an independent pool for a state with no sourced
party-registration breakdown) is built from a real, disclosed, DATA-
DERIVED national baseline — computed fresh from whatever real rows exist
in the DB at query time, not a number typed into this file — never a
guess invented from nothing; see compute_national_fallbacks.

Methodology, in order:

1. Actual recent share (compute_actual_share): the whole computation is
   grounded in exactly the two most recent real electoral cycles — the
   last presidential election (2024 President) and the last midterm cycle
   (2022 Senate and/or Governor, averaged together if the state had both).
   Each of these (up to two) office-type groups contributes one equally-
   weighted "vote" to a county's (and the state's) own real recent two-
   party Republican share, same "each office type is one vote" principle
   used throughout this module.

2. Turnout (compute_estimated_turnout): NOT simply 2024's real presidential
   turnout carried over unchanged — a 2026 midterm's real turnout is
   structurally much lower than a presidential year's (real, confirmed
   across every state in this app's own data with both years loaded: 2022
   midterm turnout averaged ~72% of that same state's 2024 presidential
   turnout, ranging ~57%-80%). Each state's own real 2022-vs-2024 ratio is
   used directly where that state has both real numbers; a state that
   hasn't had its own 2022 Senate/Governor county data sourced yet falls
   back to the real, dynamically-computed NATIONAL MEDIAN of that same
   ratio across every state that does (see compute_national_fallbacks) —
   an estimate, clearly weaker than a state's own real number, but still
   grounded in real observed elections rather than an assumed 100%-of-
   presidential-turnout ceiling.

3. The statewide vote-count gap (_compute_gap_votes): how many additional
   NET votes — all breaking for the scenario's winning party, the rest of
   the real electorate unchanged — would move that party from its own real
   recent share (step 1) to the scenario's own target share, given the
   real/estimated turnout from step 2. The target itself is not a bare 51%:
   see step 3a.

3a. Independent-wave buffer (the swing term folded into target_share_for_
   winner inside compute_state_scenario): a plain 51% target implicitly
   assumes every persuadable/independent voter who moves, moves TOWARD the
   scenario's winning party and none move away — an unrealistically one-
   sided assumption. Each scenario instead targets 51% *plus* half of a
   real, observed swing figure: that state's own real |2024 PRESIDENT
   share − 2022 MIDTERM share| two-party swing if both real cycles exist
   for it, else the real national median of that same swing (see
   compute_national_fallbacks) — a real, empirical stand-in for "how much
   could this electorate's independents/persuadables plausibly move against
   the target party instead," derived entirely from real vote totals, not
   from voter-registration data at all (so it applies uniformly regardless
   of whether a state has any sourced party-registration breakdown). Halved
   as a deliberate, disclosed conservative choice — the full observed swing
   also reflects turnout-composition change already captured by step 2, so
   using all of it here would double-count part of the same real effect.

3b. Worst case, both directions (is_worst_case_defection inside
   compute_state_scenario): a state whose target party's own real recent
   share ALREADY clears the buffered target is NOT left at that real,
   possibly-lopsided share (an earlier version of this model did exactly
   that, which is why a heavily one-sided real state rendered as a
   blowout instead of the intended "bare 51% win" scenario). Instead, a
   real wave of that same state's own independent pool is modeled
   defecting AWAY from the target party — vote-switching within the SAME
   real/estimated turnout (no new voters, unlike step 4's own turnout
   lever) — until the target party's margin is trimmed down to the
   buffered target, capped by the real (or nationally-estimated)
   independent-pool size: only as many persuadable voters can defect as
   are modeled to actually exist. A state whose real pool genuinely isn't
   big enough to bring a real blowout all the way down to the buffered
   target reports its own honest floor instead (reached_worst_case_target
   = False) rather than forcing an unreachable number. This is what makes
   EVERY scenario a genuine "worst case, still-a-win" margin for its own
   target party, not just a floor for the states that were already close.

4. Splitting the gap between the two real levers (compute_independent_pool
   + compute_state_scenario): converting independents is tried first, up
   to the real (or, where unsourced, nationally-estimated) statewide
   independent pool size. A county with a real, sourced dem/rep
   registration breakdown (see CountyVoterRegistration) uses that exact
   real subtraction; a county with only a real registered_voters TOTAL
   (no party breakdown sourced) still gets an independent-pool figure —
   its own real total multiplied by the real, dynamically-computed
   NATIONAL AVERAGE independent share across every county that does have a
   sourced breakdown (see compute_national_fallbacks) — disclosed as an
   estimate, not confused with the exact sourced figure, but no longer
   simply omitted the way it used to be. Only a county with no
   CountyVoterRegistration row at all (no total sourced yet, or — as with
   North Dakota — a real state that has no voter registration in the first
   place) has no independent figure whatsoever, None rather than a guess.
   Whatever the independent pool can't cover is closed via additional
   turnout (new voters, 100% breaking for the winning party).

5. Per-county distribution (_proportional_allocation): the statewide
   turnout-lever total is distributed across counties in proportion to
   each county's own real recent votes for the winning party (that's
   mechanically where campaigns would look for more of their own
   supporters to turn out); the statewide independent-lever total is
   distributed in proportion to each county's own real (or nationally-
   estimated) independent count. Largest-remainder rounding keeps the
   per-county whole-vote splits summing exactly to the statewide total
   instead of drifting from naive per-county round().

compute_county_lean is kept in this module for a completely separate
caller (routes_map._ap_style_projected_winner, corroborating this app's
own AP-style election-night call projection) — it answers a different
question (each county's DEVIATION from a neutral 0.5 baseline, averaged
across all of President/Senate/Governor since 2000) than
compute_actual_share above (each county's own real RECENT combined share,
restricted to just the last two cycles) and must keep its own full
historical window; that caller's accuracy is not part of what this
redesign changed and its methodology is left untouched here.
"""
from __future__ import annotations

from collections import defaultdict
import math
from statistics import median, quantiles

from sqlalchemy.orm import Session

from app.models.election import (
    AlaskaHouseDistrictHistoricalResult, AlaskaHouseDistrictVoterRegistration,
    County, CountyVoterRegistration, HistoricalCountyResult, HistoricalOfficeType,
)

# Alaska's own real per-State-House-District data (see
# AlaskaHouseDistrictHistoricalResult's own docstring) stands in for the
# ordinary County-keyed fetches below ONLY inside compute_state_scenario --
# every other real consumer of HistoricalCountyResult/CountyVoterRegistration
# (routes_map._ap_style_projected_winner via compute_county_lean, the Voter
# Registration Map) keeps using Alaska's real borough-level rows unchanged,
# a completely separate, unrelated real use of those same two tables.
ALASKA_FIPS = "02"

# Target Republican two-party share for each scenario — the Democratic
# share is always 1 minus this, so "51%" and "49%" are the same number
# viewed from each party's side, never independently tunable. The real
# published model solves these shares directly. Only the legacy lever
# calculator adds the old buffer described in its docstring.
SCENARIOS = {"GOP_51": 0.51, "DEM_51": 0.49}
EXACT_MODEL_PREFIX = "Modeled 51% scenario:"


def is_exact_margin_office(office) -> bool:
    """Identify versioned model descriptions without changing the DB schema."""
    return bool((office.description or "").startswith(EXACT_MODEL_PREFIX))

# The two real electoral cycles this whole model is grounded in — the most
# recent presidential election and the most recent midterm cycle. Deliberately
# NOT "since 2000": see module docstring point 1 for why only these two.
_PRESIDENT_YEAR = 2024
_MIDTERM_YEAR = 2022

# Safe, pre-real-data defaults for compute_national_fallbacks -- only ever
# used if literally zero states anywhere have both real 2022 and 2024 data
# loaded yet (not true today: see that function's own docstring). A ratio
# of 1.0 and a swing of 0.0 are exactly the OLD model's own implicit
# assumptions (2024 turnout carried over unchanged, a bare 51% target with
# no buffer) -- a graceful degrade back to the prior behavior, never a
# crash or an invented number.
_DEFAULT_MIDTERM_TURNOUT_RATIO = 1.0
_DEFAULT_SWING = 0.0
_DEFAULT_INDEPENDENT_SHARE = 0.0


def _two_party_share(rep: int | None, dem: int | None) -> float | None:
    """Republican share of the two-party (R+D) vote, or None if there's no
    genuine two-party contest to measure (uncontested, third-party-only, or
    missing data) — such an election is excluded entirely rather than
    treated as a 0 or a tie."""
    if rep is None or dem is None:
        return None
    total = rep + dem
    if total <= 0:
        return None
    return rep / total


def compute_county_lean(rows: list[HistoricalCountyResult]) -> dict[str, float]:
    """Real per-county DEVIATION from a neutral 0.5 baseline, averaged
    across all of President/Senate/Governor since 2000 — kept for
    routes_map._ap_style_projected_winner's own real, separate use (see
    this module's docstring for why it isn't part of the Margin Map
    scenario computation below). For each of the three office-type groups,
    average that group's per-election deviation of the county's real two-
    party R-share from that same election's real statewide two-party
    R-share, then average the (up to 3) group-level numbers that have data
    — so a state with 8 Senate elections since 2000 doesn't out-vote the
    presidential signal purely by having more data points; each office type
    is one equally-weighted "vote" on the county's lean regardless of how
    many individual elections back it. Pure function over a list of
    HistoricalCountyResult-like objects (no DB access).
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


def _relevant_group(row: HistoricalCountyResult) -> str | None:
    """Which of the two real cycles this row belongs to, or None if it's
    outside that scope (e.g. a 2020 President row, or a 2018 Senate row —
    real historical data this model simply doesn't use anymore)."""
    if row.office_type == HistoricalOfficeType.PRESIDENT and row.year == _PRESIDENT_YEAR:
        return "PRESIDENT"
    if row.office_type in (HistoricalOfficeType.SENATE, HistoricalOfficeType.GOVERNOR) and row.year == _MIDTERM_YEAR:
        return "MIDTERM"
    return None


def fetch_historical_rows(db: Session, state_fips: str) -> list[HistoricalCountyResult]:
    return (
        db.query(HistoricalCountyResult)
        .filter(HistoricalCountyResult.state_fips == state_fips)
        .all()
    )


def fetch_all_historical_rows(db: Session) -> list[HistoricalCountyResult]:
    """Every real state's own HistoricalCountyResult rows in one query —
    used once by compute_national_fallbacks rather than once per state, so
    computing the 51 states' worth of scenarios doesn't refetch the whole
    table 51 times over (see ingestion/compute_margin_scenarios.py)."""
    return db.query(HistoricalCountyResult).all()


def fetch_ak_district_historical_rows(db: Session) -> list[AlaskaHouseDistrictHistoricalResult]:
    """Alaska's own real district-keyed counterpart to fetch_historical_rows
    -- see AlaskaHouseDistrictHistoricalResult's own docstring for scope
    (only 2022/2024, the two real cycles this whole model uses). Used only
    by compute_state_scenario's own Alaska branch."""
    return db.query(AlaskaHouseDistrictHistoricalResult).all()


def fetch_ak_district_voter_registration_rows(db: Session) -> list[AlaskaHouseDistrictVoterRegistration]:
    """Alaska's own real district-keyed counterpart to fetch_voter_
    registration_rows -- used only by compute_state_scenario's own Alaska
    branch."""
    return db.query(AlaskaHouseDistrictVoterRegistration).all()


def fetch_voter_registration_rows(db: Session, state_fips: str) -> list[CountyVoterRegistration]:
    return (
        db.query(CountyVoterRegistration)
        .join(County, CountyVoterRegistration.county_fips == County.fips)
        .filter(County.state_fips == state_fips)
        .all()
    )


def fetch_all_voter_registration_rows(db: Session) -> list[CountyVoterRegistration]:
    """Every real state's own CountyVoterRegistration rows in one query —
    same one-query-not-51 reasoning as fetch_all_historical_rows above."""
    return db.query(CountyVoterRegistration).all()


def compute_actual_share(
    rows: list[HistoricalCountyResult],
) -> tuple[dict[str, float], float | None]:
    """See module docstring point 1. Pure function over a list of
    HistoricalCountyResult-like objects (no DB access) — unit-testable with
    plain in-memory instances. Returns (county_fips -> real recent two-
    party Republican share, state's own real recent two-party Republican
    share or None if neither cycle has usable data for this state at all).
    """
    # group -> (office_type, year, race_label) -> rows in that one real election
    elections: dict[str, dict[tuple, list[HistoricalCountyResult]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        group = _relevant_group(row)
        if group is None:
            continue
        elections[group][(row.office_type, row.year, row.race_label)].append(row)

    # group -> county_fips -> list of per-election shares (only >1 when a
    # state had both a 2022 Senate AND Governor race — the MIDTERM group
    # then averages those two into one number before it's treated as a
    # single "vote" alongside PRESIDENT below).
    group_county_shares: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    group_state_shares: dict[str, list[float]] = defaultdict(list)

    for group, by_election in elections.items():
        for election_rows in by_election.values():
            state_rep = sum((r.rep_votes or 0) for r in election_rows)
            state_dem = sum((r.dem_votes or 0) for r in election_rows)
            state_share = _two_party_share(state_rep, state_dem)
            if state_share is not None:
                group_state_shares[group].append(state_share)
            for row in election_rows:
                if row.county_fips is None:
                    continue
                county_share = _two_party_share(row.rep_votes, row.dem_votes)
                if county_share is not None:
                    group_county_shares[group][row.county_fips].append(county_share)

    # Average within each group first, then equal-weight the (up to two)
    # groups together — same two-stage averaging as the prior model, just
    # over two groups instead of three, and one election per group instead
    # of many.
    county_group_avg: dict[str, dict[str, float]] = defaultdict(dict)
    for group, by_county in group_county_shares.items():
        for fips, shares in by_county.items():
            county_group_avg[fips][group] = sum(shares) / len(shares)

    state_group_avg = {group: sum(shares) / len(shares) for group, shares in group_state_shares.items()}

    county_actual_share = {
        fips: sum(group_avgs.values()) / len(group_avgs) for fips, group_avgs in county_group_avg.items()
    }
    state_actual_share = sum(state_group_avg.values()) / len(state_group_avg) if state_group_avg else None
    return county_actual_share, state_actual_share


def _state_group_shares(rows: list[HistoricalCountyResult]) -> dict[str, float]:
    """Real STATE-level two-party share for each of the two real cycles,
    kept SEPARATE — e.g. {"PRESIDENT": 0.523, "MIDTERM": 0.481} — unlike
    compute_actual_share's own state_actual_share (which blends the two
    groups into one number for the scenario's baseline share). Used only to
    measure the real swing BETWEEN the two cycles (see
    compute_swing_and_ratio below): a state missing one of the two real
    cycles simply won't have that key, same "excluded, not guessed"
    convention as everywhere else in this module.
    """
    elections: dict[str, dict[tuple, list[HistoricalCountyResult]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        group = _relevant_group(row)
        if group is None:
            continue
        elections[group][(row.office_type, row.year, row.race_label)].append(row)

    group_state_shares: dict[str, list[float]] = defaultdict(list)
    for group, by_election in elections.items():
        for election_rows in by_election.values():
            state_rep = sum((r.rep_votes or 0) for r in election_rows)
            state_dem = sum((r.dem_votes or 0) for r in election_rows)
            share = _two_party_share(state_rep, state_dem)
            if share is not None:
                group_state_shares[group].append(share)
    return {group: sum(shares) / len(shares) for group, shares in group_state_shares.items()}


def compute_turnout_baseline(rows: list[HistoricalCountyResult]) -> dict[str, int]:
    """Real per-county 2024 presidential two-party turnout only — the most
    recent, most representative real PRESIDENTIAL electorate size. This is
    the real number compute_estimated_turnout below scales down from (see
    that function and module docstring point 2) — kept as its own function
    since it's also the real per-county denominator compute_national_
    fallbacks uses to measure each state's own real midterm/presidential
    turnout ratio. A county absent from this dict (no 2024 President row)
    is excluded from every scenario, not defaulted to some other year."""
    baseline: dict[str, int] = {}
    for row in rows:
        if row.office_type != HistoricalOfficeType.PRESIDENT or row.year != _PRESIDENT_YEAR:
            continue
        if row.county_fips is None:
            continue
        total = (row.rep_votes or 0) + (row.dem_votes or 0)
        if total <= 0:
            continue
        baseline[row.county_fips] = total
    return baseline


def _midterm_turnout(rows: list[HistoricalCountyResult]) -> dict[str, int]:
    """Real per-county 2022 midterm turnout — averaged across Senate and
    Governor when a state's own county had both real races (the same real
    voters in the same real election; each race's own real total can
    differ slightly from ballot roll-off, so an average, not a sum, is the
    real per-election turnout estimate). A county absent from this dict
    had no real 2022 Senate/Governor row at all."""
    by_office: dict[str, dict[HistoricalOfficeType, int]] = defaultdict(dict)
    for row in rows:
        if row.office_type not in (HistoricalOfficeType.SENATE, HistoricalOfficeType.GOVERNOR):
            continue
        if row.year != _MIDTERM_YEAR or row.county_fips is None:
            continue
        total = (row.rep_votes or 0) + (row.dem_votes or 0)
        if total <= 0:
            continue
        by_office[row.county_fips][row.office_type] = total
    return {fips: round(sum(totals.values()) / len(totals)) for fips, totals in by_office.items()}


def compute_national_fallbacks(
    all_historical_rows: list[HistoricalCountyResult],
    all_voter_reg_rows: list[CountyVoterRegistration],
) -> dict[str, float]:
    """Real, empirically-derived national estimates used ONLY where a
    state/county's own real data can't support the same real calculation
    directly — computed fresh from whatever real rows exist across EVERY
    state at query time (never a number typed into this file), so coverage
    and accuracy improve automatically as more real 2022 results or more
    real party-registration breakdowns get sourced for additional states,
    with no code change required. Returns:

      {"midterm_turnout_ratio": float, "swing": float, "independent_share": float,
       "swing_outlier_threshold": float | None}

    midterm_turnout_ratio: the real MEDIAN of (2022 midterm turnout / 2024
      presidential turnout) across every state that has both real numbers
      — median, not mean, since a single small or structurally unusual
      state's race (e.g. a ranked-choice multi-candidate Senate race) can
      otherwise skew a small-n average heavily; confirmed live with this
      app's own real loaded data (one state's own real swing was ~5x the
      next-largest, confirmed to be exactly this kind of outlier).
    swing: the real MEDIAN of |2024 PRESIDENT share − 2022 MIDTERM share|
      (each state's own real two-party Republican share) across that same
      set of states — see module docstring point 3a for how this is used.
    swing_outlier_threshold: the real Tukey fence (Q3 + 1.5*IQR) over that
      same real per-state swing distribution, or None when too few states
      (<4) have both real cycles loaded to support real quartiles yet.
      compute_state_scenario uses this to decide whether a STATE'S OWN
      swing is itself reliable enough to use directly (see that function's
      own comment) — confirmed live: Alaska's own real 22.6-point swing is
      a genuine statistical outlier (its real 2022 Senate race was decided
      under top-four/ranked-choice voting, a structurally different real
      mechanism from the plain two-candidate comparison every other
      state's own 2022 Senate/Governor race gives this metric), nowhere
      close to the next-highest real state (Hawaii, 6.4 points) — without
      this check, Alaska's own buffered target balloons from the intended
      ~51% to ~62%, the same real distortion this file's own median-not-
      mean choice already protects the NATIONAL fallback from, just not
      (until now) a state using its OWN real-but-unreliable data directly.
    independent_share: the real, aggregate (voter-weighted, not state-
      averaged) share of registered voters that are independent —
      registered_voters minus real sourced dem/rep registration — across
      every county with a real, sourced party-registration breakdown.
    """
    by_state: dict[str, list[HistoricalCountyResult]] = defaultdict(list)
    for row in all_historical_rows:
        if row.state_fips:
            by_state[row.state_fips].append(row)

    turnout_ratios: list[float] = []
    swings: list[float] = []
    for state_rows in by_state.values():
        pres_turnout = compute_turnout_baseline(state_rows)
        midterm_turnout = _midterm_turnout(state_rows)
        state_pres = sum(pres_turnout.values())
        state_midterm = sum(midterm_turnout.values())
        if state_pres > 0 and state_midterm > 0:
            turnout_ratios.append(state_midterm / state_pres)

        group_shares = _state_group_shares(state_rows)
        if "PRESIDENT" in group_shares and "MIDTERM" in group_shares:
            swings.append(abs(group_shares["PRESIDENT"] - group_shares["MIDTERM"]))

    total_registered = 0
    total_dem = 0
    total_rep = 0
    for row in all_voter_reg_rows:
        if row.dem_registered_voters is None or row.rep_registered_voters is None:
            continue
        total_registered += row.registered_voters
        total_dem += row.dem_registered_voters
        total_rep += row.rep_registered_voters

    # Real Tukey fence over the same real per-state swings above -- needs
    # at least 4 real states to support real quartiles; fewer than that
    # and swing_outlier_threshold is None (no real outlier check attempted
    # rather than one built on too few real data points to mean anything).
    swing_outlier_threshold = None
    if len(swings) >= 4:
        q1, _, q3 = quantiles(swings, n=4)
        swing_outlier_threshold = q3 + 1.5 * (q3 - q1)

    return {
        "midterm_turnout_ratio": median(turnout_ratios) if turnout_ratios else _DEFAULT_MIDTERM_TURNOUT_RATIO,
        "swing": median(swings) if swings else _DEFAULT_SWING,
        "swing_outlier_threshold": swing_outlier_threshold,
        "independent_share": (
            max(0.0, (total_registered - total_dem - total_rep) / total_registered)
            if total_registered > 0 else _DEFAULT_INDEPENDENT_SHARE
        ),
    }


def compute_estimated_turnout(
    rows: list[HistoricalCountyResult], national_midterm_turnout_ratio: float,
) -> tuple[dict[str, int], bool]:
    """See module docstring point 2. Real 2024 presidential turnout (per
    county) scaled down by ONE real statewide ratio — that state's own real
    (2022 midterm turnout / 2024 presidential turnout) if the state has
    real county data for both years, else the real national fallback ratio
    passed in (see compute_national_fallbacks). A single statewide ratio,
    not a per-county one, is applied uniformly to every county's own real
    2024 count — county-to-county relative size still comes entirely from
    that county's own real 2024 result, only the overall statewide LEVEL is
    adjusted down to a realistic midterm expectation. Returns (county_fips
    -> estimated turnout, used_this_states_own_real_2022_data).
    """
    pres_turnout = compute_turnout_baseline(rows)
    midterm_turnout = _midterm_turnout(rows)
    state_pres = sum(pres_turnout.values())
    state_midterm = sum(midterm_turnout.values())

    if state_pres > 0 and state_midterm > 0:
        ratio = state_midterm / state_pres
        used_own_data = True
    else:
        ratio = national_midterm_turnout_ratio
        used_own_data = False

    estimated = {fips: max(1, round(votes * ratio)) for fips, votes in pres_turnout.items()}
    return estimated, used_own_data


def compute_independent_pool(
    rows: list[CountyVoterRegistration], national_independent_share: float,
) -> tuple[dict[str, int], set[str]]:
    """See module docstring point 4. A county with a real, sourced dem/rep
    registration breakdown gets the exact real subtraction (registered_voters
    minus real dem_registered_voters minus real rep_registered_voters). A
    county with only a real registered_voters TOTAL (no party breakdown
    sourced) still gets a figure — its own real total times the real
    national_independent_share passed in (see compute_national_fallbacks)
    — flagged in the returned set so callers can disclose it as an
    estimate rather than confuse it with the exact sourced figure. A county
    with no CountyVoterRegistration row at all has no figure whatsoever
    (absent from the dict), never a guess with nothing real behind it.
    Returns (county_fips -> independent count, {county_fips that used the
    national-share estimate rather than a real sourced breakdown}).
    """
    pool: dict[str, int] = {}
    estimated_fips: set[str] = set()
    for row in rows:
        if row.dem_registered_voters is not None and row.rep_registered_voters is not None:
            pool[row.county_fips] = max(0, row.registered_voters - row.dem_registered_voters - row.rep_registered_voters)
        else:
            pool[row.county_fips] = max(0, round(row.registered_voters * national_independent_share))
            estimated_fips.add(row.county_fips)
    return pool, estimated_fips


def _compute_gap_votes(actual_share_for_winner: float, target_share_for_winner: float, total_turnout: int) -> int:
    """See module docstring points 3/3a. Solves for X in
    (actual_votes_for_winner + X) / (total_turnout + X) = target_share_for_winner,
    i.e. how many additional votes — all for the winning party, the rest of
    the real electorate held fixed — would reach the target share (already
    including the independent-wave buffer by the time it's passed in here).
    0 (never negative) when the winning party's real recent share already
    clears the target."""
    if actual_share_for_winner >= target_share_for_winner:
        return 0
    actual_votes_for_winner = actual_share_for_winner * total_turnout
    x = (target_share_for_winner * total_turnout - actual_votes_for_winner) / (1 - target_share_for_winner)
    return max(0, round(x))


def _proportional_allocation(total_to_allocate: int, weights: dict[str, float]) -> dict[str, int]:
    """Splits `total_to_allocate` whole votes across `weights`' keys in
    proportion to their real weight (each county's own real recent votes
    for the winning party, for the turnout lever; each county's own real
    or nationally-estimated independent count, for the conversion lever).
    Largest-remainder method (the same real apportionment technique used
    for seat allocation) — per-county whole numbers sum EXACTLY to
    total_to_allocate rather than drifting from naive per-county round().
    """
    weight_sum = sum(weights.values())
    if total_to_allocate <= 0 or weight_sum <= 0:
        return {fips: 0 for fips in weights}
    raw = {fips: total_to_allocate * w / weight_sum for fips, w in weights.items()}
    floors = {fips: int(v) for fips, v in raw.items()}
    remainder = total_to_allocate - sum(floors.values())
    by_fraction_desc = sorted(raw, key=lambda fips: raw[fips] - floors[fips], reverse=True)
    for fips in by_fraction_desc[:remainder]:
        floors[fips] += 1
    return floors


def calibrate_fixed_turnout(shares: dict[str, float], turnout: dict[str, int], target_rep_share: float) -> dict[str, tuple[int, int]]:
    """A common odds shift preserves the historical geographic ordering and
    bounds shares in [0, 1]. Largest remainders hit the statewide target within
    half a vote while keeping every unit's modeled turnout unchanged.
    This is a hypothetical distribution, not a forecast or campaign strategy.
    """
    if not 0 < target_rep_share < 1:
        raise ValueError("The scenario target must be between zero and one")
    keys = sorted(set(shares) & set(turnout))
    if not keys:
        return {}
    if any(type(turnout[k]) is not int or turnout[k] <= 0 or not math.isfinite(shares[k]) or not 0 <= shares[k] <= 1 for k in keys):
        raise ValueError("Scenarios require finite historical shares and positive whole-vote turnout")
    total = sum(turnout[k] for k in keys)
    logits = {}
    for k in keys:
        p = max(1e-9, min(1 - 1e-9, shares[k]))
        logits[k] = math.log(p / (1 - p))
    low, high = -50.0, 50.0
    for _ in range(80):
        shift = (low + high) / 2
        projected = sum(turnout[k] / (1 + math.exp(-(logits[k] + shift))) for k in keys)
        if projected < target_rep_share * total:
            low = shift
        else:
            high = shift
    expected = {k: turnout[k] / (1 + math.exp(-(logits[k] + (low + high) / 2))) for k in keys}
    rep = {k: math.floor(expected[k]) for k in keys}
    remainder = math.floor(target_rep_share * total + .5) - sum(rep.values())
    if not 0 <= remainder <= len(keys):
        raise ArithmeticError("Scenario calibration did not converge")
    for k in sorted(keys, key=lambda k: (-(expected[k] - rep[k]), k))[:remainder]:
        rep[k] += 1
    return {k: (rep[k], turnout[k] - rep[k]) for k in keys}


def compute_close_state_scenario(db: Session, state_fips: str, target_rep_share: float,
                                 national_fallbacks: dict[str, float] | None = None) -> dict | None:
    """Current Margin Map model: true 51/49, fixed turnout, no swing buffer.
    Keep the legacy lever calculator below available for existing callers;
    ingestion publishes this bounded, mathematically calibrated model instead.
    Unmatched/missing source geography is excluded, never assigned fabricated
    baseline votes. Alaska retains its actual reporting districts.
    """
    if national_fallbacks is None:
        national_fallbacks = compute_national_fallbacks(fetch_all_historical_rows(db), fetch_all_voter_registration_rows(db))
    rows = fetch_ak_district_historical_rows(db) if state_fips == ALASKA_FIPS else fetch_historical_rows(db, state_fips)
    turnout, own_turnout = compute_estimated_turnout(rows, national_fallbacks["midterm_turnout_ratio"])
    # Alaska's 2022 Senate/Governor fields include multi-Republican and
    # independent contests. They inform turnout, but their D/R-only ratios
    # are not a comparable baseline for a generic two-party contest.
    share_rows = [r for r in rows if r.year == _PRESIDENT_YEAR and r.office_type == HistoricalOfficeType.PRESIDENT] if state_fips == ALASKA_FIPS else rows
    shares, _ = compute_actual_share(share_rows)
    votes = calibrate_fixed_turnout(shares, turnout, target_rep_share)
    if not votes:
        return None
    return {
        "method": "fixed_turnout_odds_swing", "target_rep_share": target_rep_share,
        "uses_ak_presidential_baseline": state_fips == ALASKA_FIPS,
        "county_votes": votes, "county_turnout_needed": {k: 0 for k in votes},
        "county_independents_needed": {k: None for k in votes},
        "county_independents_available": {k: None for k in votes},
        "state_turnout_needed": 0, "state_independents_needed": None, "state_independents_available": None,
        "used_own_turnout_data": own_turnout, "used_own_swing_data": False,
        "used_estimated_independents": False, "swing_outlier_excluded": False,
        "swing_buffer": 0.0, "is_worst_case_defection": False, "reached_worst_case_target": True,
    }


def compute_state_scenario(
    db: Session, state_fips: str, target_rep_share: float, national_fallbacks: dict[str, float] | None = None,
) -> dict | None:
    """Orchestrates fetch + the pure functions above for one state and one
    scenario's target Republican share. `national_fallbacks` should be the
    output of compute_national_fallbacks, computed ONCE and passed in by a
    caller that's looping over every state (see ingestion/
    compute_margin_scenarios.py) — left None here only for convenience
    (standalone calls, tests), which computes it fresh from this same DB
    on every call rather than reusing a shared one.

    Returns None if this state has no counties with both a real recent
    share and a real 2024 turnout baseline (nothing to build a scenario
    from yet) — the ingestion driver skips the state entirely in that case
    rather than writing an empty/fabricated race. Otherwise returns:

    {
      "county_votes": {fips: (rep_votes, dem_votes)},
      "county_turnout_needed": {fips: int},
      "county_independents_needed": {fips: int | None},
      "county_independents_available": {fips: int | None},
      "state_turnout_needed": int,
      "state_independents_needed": int | None,
      "state_independents_available": int | None,
      "used_own_turnout_data": bool,
      "used_own_swing_data": bool,
      "used_estimated_independents": bool,
      "swing_buffer": float,
      "is_worst_case_defection": bool,
      "reached_worst_case_target": bool,
    }

    Every scenario now lands at the buffered target (see "worst case"
    below) rather than only ever moving a trailing party UP to it: a state
    where the target party's real recent share ALREADY clears the target
    is not left at its own real, possibly-lopsided share. Instead
    is_worst_case_defection is True and a real wave of that state's own
    independent pool is modeled defecting AWAY from the target party —
    "the worst case victory," a bare, fragile win even here — capped by
    the real (or nationally-estimated) size of that pool, since only ever
    as many real persuadable voters can defect as are real modeled to
    exist. reached_worst_case_target is False when that real pool isn't
    even large enough to bring a real blowout state all the way down to
    the buffered target — the honest floor for that state is reported
    instead of forcing an unreachable number. independents_needed is
    NEGATIVE in this branch (independents leaving the target party) and
    POSITIVE in the ordinary branch below (independents joining it) — the
    sign itself is the direction, not just the magnitude.

    independents_needed/independents_available are None (county- and
    state-level alike) exactly where there's no real registered_voters
    total to draw from at all — never a guessed number with nothing real
    behind it (see compute_independent_pool).
    """
    if national_fallbacks is None:
        national_fallbacks = compute_national_fallbacks(fetch_all_historical_rows(db), fetch_all_voter_registration_rows(db))

    # Alaska: real district-level rows (see AlaskaHouseDistrictHistoricalResult's
    # own docstring) instead of the ordinary County-keyed fetch -- Alaska's
    # real Senate/Governor/House races (and now its own historical baseline)
    # are attributed to its 40 real State House Districts everywhere else in
    # this app; boroughs have no real per-locality data for the two cycles
    # this model actually uses (2022 Senate/Governor, 2024 President).
    rows = fetch_ak_district_historical_rows(db) if state_fips == ALASKA_FIPS else fetch_historical_rows(db, state_fips)
    turnout, used_own_turnout_data = compute_estimated_turnout(rows, national_fallbacks["midterm_turnout_ratio"])
    county_actual_share, state_actual_share = compute_actual_share(rows)
    county_fips_list = [f for f in county_actual_share if f in turnout]
    if not county_fips_list or state_actual_share is None:
        return None

    winning_party = "REP" if target_rep_share > 0.5 else "DEM"
    target_share_for_winner = target_rep_share if winning_party == "REP" else 1 - target_rep_share
    actual_share_for_winner = state_actual_share if winning_party == "REP" else 1 - state_actual_share

    # Independent-wave buffer -- see module docstring point 3a. Padding the
    # TARGET (not just reporting the swing alongside it) is what makes each
    # scenario actually harder to reach when this state's electorate has
    # historically been more volatile, rather than a number shown but not
    # acted on.
    group_shares = _state_group_shares(rows)
    swing_outlier_threshold = national_fallbacks.get("swing_outlier_threshold")
    own_swing = None
    if "PRESIDENT" in group_shares and "MIDTERM" in group_shares:
        own_swing = abs(group_shares["PRESIDENT"] - group_shares["MIDTERM"])
    # A state's own real swing is only trusted when it isn't a real,
    # confirmed statistical outlier against every other state's own same
    # real metric (see compute_national_fallbacks' own swing_outlier_
    # threshold comment -- Alaska's real 22.6-point swing, from a real
    # 2022 Senate race decided under top-four/ranked-choice voting, is
    # exactly this case). An outlier state falls back to the real
    # national median the same way a state with no real swing data at
    # all does, rather than letting one real structurally-unusual race
    # balloon that state's own buffered target away from every other
    # state's own ~51% scenario.
    if own_swing is not None and (swing_outlier_threshold is None or own_swing <= swing_outlier_threshold):
        swing = own_swing
        used_own_swing_data = True
    else:
        swing = national_fallbacks["swing"]
        used_own_swing_data = False
    buffered_target_share_for_winner = min(0.99, target_share_for_winner + swing / 2)

    total_turnout = sum(turnout[f] for f in county_fips_list)

    voter_reg_rows = (
        fetch_ak_district_voter_registration_rows(db)
        if state_fips == ALASKA_FIPS
        else fetch_voter_registration_rows(db, state_fips)
    )
    full_pool, estimated_fips = compute_independent_pool(voter_reg_rows, national_fallbacks["independent_share"])
    independent_pool = {fips: count for fips, count in full_pool.items() if fips in county_fips_list}
    used_estimated_independents = bool(estimated_fips & set(independent_pool))
    total_independents = sum(independent_pool.values()) if independent_pool else None

    winner_actual_votes = {
        f: (county_actual_share[f] if winning_party == "REP" else 1 - county_actual_share[f]) * turnout[f]
        for f in county_fips_list
    }
    actual_votes_for_winner_total = sum(winner_actual_votes.values())

    is_worst_case_defection = actual_share_for_winner >= buffered_target_share_for_winner

    county_votes: dict[str, tuple[int, int]] = {}
    county_turnout_needed: dict[str, int] = {}
    county_independents_needed: dict[str, int | None] = {}
    county_independents_available: dict[str, int | None] = {}

    if is_worst_case_defection:
        # "Worst case victory" -- see this function's own docstring above.
        # Real votes shift from the target party to the other side (the
        # SAME fixed real/estimated turnout, no new voters), capped by the
        # real independent pool: only as many persuadable voters can
        # defect as are modeled to actually exist.
        defection_wanted = max(0, round(actual_votes_for_winner_total - buffered_target_share_for_winner * total_turnout))
        defection_actual = min(defection_wanted, total_independents) if total_independents else 0
        reached_worst_case_target = defection_actual >= defection_wanted

        defection_alloc = _proportional_allocation(defection_actual, winner_actual_votes)
        for f in county_fips_list:
            actual_rep = round(county_actual_share[f] * turnout[f])
            actual_dem = turnout[f] - actual_rep
            shifted = defection_alloc.get(f, 0)
            if winning_party == "REP":
                county_votes[f] = (actual_rep - shifted, actual_dem + shifted)
            else:
                county_votes[f] = (actual_rep + shifted, actual_dem - shifted)
            county_turnout_needed[f] = 0
            county_independents_available[f] = independent_pool.get(f)
            county_independents_needed[f] = -shifted if f in independent_pool else None

        turnout_needed_total = 0
        independents_needed_total = -defection_actual if independent_pool else None
    else:
        # Ordinary path: the target party is trailing the buffered target,
        # closed via converting independents (up to the real pool) then
        # additional real/estimated turnout -- unchanged from the original
        # model.
        gap_votes = _compute_gap_votes(actual_share_for_winner, buffered_target_share_for_winner, total_turnout)
        reached_worst_case_target = True  # new turnout has no ceiling in this model -- always reachable

        if total_independents is None:
            independents_needed_total = None
            turnout_needed_total = gap_votes
        else:
            independents_needed_total = min(gap_votes, total_independents)
            turnout_needed_total = max(0, gap_votes - total_independents)

        turnout_alloc = _proportional_allocation(turnout_needed_total, winner_actual_votes)
        indep_alloc = (
            _proportional_allocation(independents_needed_total, independent_pool)
            if independents_needed_total
            else {f: 0 for f in independent_pool}
        )

        for f in county_fips_list:
            actual_rep = round(county_actual_share[f] * turnout[f])
            actual_dem = turnout[f] - actual_rep
            added = turnout_alloc.get(f, 0) + indep_alloc.get(f, 0)
            if winning_party == "REP":
                county_votes[f] = (actual_rep + added, actual_dem)
            else:
                county_votes[f] = (actual_rep, actual_dem + added)

            county_turnout_needed[f] = turnout_alloc.get(f, 0)
            county_independents_available[f] = independent_pool.get(f)
            county_independents_needed[f] = indep_alloc.get(f) if f in independent_pool else None

    return {
        "county_votes": county_votes,
        "county_turnout_needed": county_turnout_needed,
        "county_independents_needed": county_independents_needed,
        "county_independents_available": county_independents_available,
        "state_turnout_needed": turnout_needed_total,
        "state_independents_needed": independents_needed_total,
        "state_independents_available": total_independents,
        "used_own_turnout_data": used_own_turnout_data,
        "used_own_swing_data": used_own_swing_data,
        # True only in the real outlier-exclusion case (own_swing exists
        # but got rejected) -- distinct from used_own_swing_data=False
        # meaning no real swing data existed for this state at all, so a
        # caller (see ingestion/compute_margin_scenarios.py's own
        # swing_text) can phrase the two real cases honestly instead of
        # conflating "not sourced yet" with "sourced, but rejected as an
        # outlier."
        "swing_outlier_excluded": own_swing is not None and not used_own_swing_data,
        "used_estimated_independents": used_estimated_independents,
        "swing_buffer": swing,
        "is_worst_case_defection": is_worst_case_defection,
        "reached_worst_case_target": reached_worst_case_target,
    }
