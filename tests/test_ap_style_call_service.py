from app.services.ap_style_call_service import (
    CountyRaceState,
    GeneralElectionProjection,
    is_general_election_clinched,
    observed_swing,
    project_general_election,
)


def _county(fips, rep, dem, other=0, pct=1.0):
    return CountyRaceState(county_fips=fips, rep_votes=rep, dem_votes=dem, other_votes=other, pct_reporting=pct)


# ---------- observed_swing ----------

def test_observed_swing_none_when_no_county_has_historical_lean():
    counties = [_county("A", 600, 400, pct=0.9)]
    assert observed_swing(counties, county_lean={}) is None


def test_observed_swing_none_when_reported_counties_are_below_the_floor():
    # 10% reporting is below _MIN_COUNTY_PCT_REPORTING_FOR_SWING (0.30).
    counties = [_county("A", 60, 40, pct=0.10)]
    assert observed_swing(counties, county_lean={"A": 0.0}) is None


def test_observed_swing_zero_when_county_matches_its_historical_lean_exactly():
    # Historical lean +0.10 (R runs 10pts above the statewide baseline
    # here) -- real current share 0.60 exactly matches 0.5+0.10, so this
    # cycle isn't deviating from history at all.
    counties = [_county("A", 600, 400, pct=0.9)]
    assert observed_swing(counties, county_lean={"A": 0.10}) == 0.0


def test_observed_swing_positive_when_county_runs_more_republican_than_history():
    # Historical lean 0.0 (neutral), real current share 0.60 -- running
    # 10pts more Republican than history alone would predict.
    counties = [_county("A", 600, 400, pct=0.9)]
    swing = observed_swing(counties, county_lean={"A": 0.0})
    assert abs(swing - 0.10) < 1e-9


def test_observed_swing_turnout_weighted_across_counties():
    # Big county A: neutral history, running +0.20 R. Tiny county B: neutral
    # history, running -0.20 R (D). A has 10x the two-party vote of B, so
    # the weighted swing should sit close to A's +0.20, not the naive
    # average of +0.20 and -0.20 (0.0).
    counties = [
        _county("A", 6000, 4000, pct=0.9),  # share 0.6 vs expected 0.5 -> +0.10 deviation
        _county("B", 300, 700, pct=0.9),  # share 0.3 vs expected 0.5 -> -0.20 deviation
    ]
    swing = observed_swing(counties, county_lean={"A": 0.0, "B": 0.0})
    # A: share 0.6, deviation +0.10, weight 10000. B: share 0.3, deviation
    # -0.20, weight 1000. Weighted = (0.10*10000 + (-0.20)*1000) / 11000.
    expected = (0.10 * 10000 + (-0.20) * 1000) / 11000
    assert abs(swing - expected) < 1e-9


def test_observed_swing_excludes_counties_with_no_lean_data_from_the_average():
    counties = [
        _county("A", 600, 400, pct=0.9),  # has lean data
        _county("B", 900, 100, pct=0.9),  # no lean data -- must be ignored entirely
    ]
    swing = observed_swing(counties, county_lean={"A": 0.0})
    assert abs(swing - 0.10) < 1e-9


# ---------- project_general_election ----------

def test_project_general_election_none_without_any_real_swing_basis():
    counties = [_county("A", 600, 400, pct=0.9)]
    assert project_general_election(counties, county_lean={}) is None


def test_project_general_election_projects_covered_county_using_lean_and_swing():
    # County A: fully reported, establishes swing (+0.10). County B: only
    # 10% reporting -- below the swing floor, so it doesn't contribute to
    # the swing calculation itself, but its own remaining votes are still
    # modeled using A's real observed swing plus B's own real historical
    # lean (-0.20), not worst-cased.
    counties = [
        _county("A", 600, 400, pct=1.0),  # neutral lean, share 0.6 -> swing +0.10
        _county("B", 10, 10, pct=0.10),  # lean -0.20; 180 more two-party votes remain
    ]
    result = project_general_election(counties, county_lean={"A": 0.0, "B": -0.20})
    assert result is not None
    # B's modeled remaining share = 0.5 + (-0.20) + 0.10 = 0.40 R / 0.60 D,
    # applied to 180 remaining two-party votes: 72 R, 108 D.
    assert result.rep_projected == 600 + 10 + 72  # A's real total + B's real+modeled total
    assert result.dem_projected == 400 + 10 + 108
    assert result.uncovered_remaining_votes == 0.0  # every county here had lean data


def test_project_general_election_worst_cases_a_county_with_no_lean_data():
    counties = [
        _county("A", 600, 400, pct=1.0),  # establishes swing
        _county("C", 50, 50, pct=0.5),  # no lean data at all -- 100 remaining votes worst-cased
    ]
    result = project_general_election(counties, county_lean={"A": 0.0})
    assert result is not None
    assert result.rep_projected == 600 + 50  # C's remainder NOT modeled/added to either side
    assert result.dem_projected == 400 + 50
    assert result.uncovered_remaining_votes == 100.0


# ---------- is_general_election_clinched ----------

def test_is_general_election_clinched_true_when_leader_survives_worst_case_uncovered_pool():
    projection = GeneralElectionProjection(rep_projected=1000, dem_projected=400, uncovered_remaining_votes=500)
    # 1000 > 400 + 500 (900) -- leader wins even if the whole uncovered pool went to the trailer.
    assert is_general_election_clinched(projection, overall_pct_reporting=0.9)


def test_is_general_election_clinched_false_when_uncovered_pool_could_flip_it():
    projection = GeneralElectionProjection(rep_projected=1000, dem_projected=400, uncovered_remaining_votes=700)
    # 1000 is NOT > 400 + 700 (1100).
    assert not is_general_election_clinched(projection, overall_pct_reporting=0.9)


def test_is_general_election_clinched_false_below_min_reporting():
    projection = GeneralElectionProjection(rep_projected=1000, dem_projected=100, uncovered_remaining_votes=0)
    assert not is_general_election_clinched(projection, overall_pct_reporting=0.3)


def test_is_general_election_clinched_false_when_reporting_is_none():
    projection = GeneralElectionProjection(rep_projected=1000, dem_projected=100, uncovered_remaining_votes=0)
    assert not is_general_election_clinched(projection, overall_pct_reporting=None)
