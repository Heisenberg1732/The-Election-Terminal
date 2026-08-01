from app.models.election import HistoricalCountyResult, HistoricalOfficeType
from app.services import margin_scenario_service as svc


def _row(county_fips, office_type, year, rep, dem, other=0, race_label="", state_fips="06"):
    return HistoricalCountyResult(
        state_fips=state_fips,
        county_fips=county_fips,
        office_type=office_type,
        year=year,
        race_label=race_label,
        rep_votes=rep,
        dem_votes=dem,
        other_votes=other,
        source_url="test",
    )


def test_two_party_share_basic():
    assert svc._two_party_share(60, 40) == 0.6
    assert svc._two_party_share(0, 0) is None
    assert svc._two_party_share(None, 40) is None


def test_compute_county_lean_single_office_type():
    # State: county A is 10pts more R than the state; county B is 10pts more D.
    # State totals: rep=600, dem=400 -> state share 0.6
    # County A: rep=70, dem=30 -> share 0.7 -> deviation +0.1
    # County B: rep=530, dem=370 -> share ~0.589 -> deviation ~ -0.011 (kept simple below)
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2020, 70, 30),
        _row("B", HistoricalOfficeType.PRESIDENT, 2020, 530, 370),
    ]
    lean = svc.compute_county_lean(rows)
    state_share = 600 / 1000
    assert lean["A"] == 0.7 - state_share
    assert abs(lean["B"] - (530 / 900 - state_share)) < 1e-9


def test_compute_county_lean_averages_across_office_types_equally():
    # County A: President deviation +0.20 (one election), Senate deviation
    # -0.20, -0.20, -0.20 (three elections) -- if elections were weighted
    # individually, Senate (3 data points) would dominate and lean would be
    # close to -0.20. Equal per-office-type weighting must average the two
    # *groups* (+0.20 and -0.20) to 0.0 instead.
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2020, 70, 30),  # county share .7, state share .5 -> +0.2
        _row("B", HistoricalOfficeType.PRESIDENT, 2020, 30, 70),
        _row("A", HistoricalOfficeType.SENATE, 2018, 30, 70),  # county share .3, state share .5 -> -0.2
        _row("B", HistoricalOfficeType.SENATE, 2018, 70, 30),
        _row("A", HistoricalOfficeType.SENATE, 2022, 30, 70),
        _row("B", HistoricalOfficeType.SENATE, 2022, 70, 30),
        _row("A", HistoricalOfficeType.SENATE, 2024, 30, 70),
        _row("B", HistoricalOfficeType.SENATE, 2024, 70, 30),
    ]
    lean = svc.compute_county_lean(rows)
    assert abs(lean["A"]) < 1e-9


def test_compute_county_lean_skips_uncontested_election():
    rows = [
        _row("A", HistoricalOfficeType.GOVERNOR, 2014, 0, 0),  # uncontested / no data -> excluded entirely
        _row("B", HistoricalOfficeType.GOVERNOR, 2014, 0, 0),
        _row("A", HistoricalOfficeType.GOVERNOR, 2018, 55, 45),
        _row("B", HistoricalOfficeType.GOVERNOR, 2018, 45, 55),
    ]
    lean = svc.compute_county_lean(rows)
    state_share = 100 / 200
    assert abs(lean["A"] - (0.55 - state_share)) < 1e-9


def test_compute_county_lean_ignores_unmatched_county_fips():
    rows = [
        _row(None, HistoricalOfficeType.PRESIDENT, 2020, 10, 10),  # unmatched county (e.g. CT crosswalk gap)
        _row("A", HistoricalOfficeType.PRESIDENT, 2020, 60, 40),
    ]
    lean = svc.compute_county_lean(rows)
    assert set(lean.keys()) == {"A"}


def test_compute_turnout_baseline_only_2024_president():
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2020, 60, 40),
        _row("A", HistoricalOfficeType.SENATE, 2024, 100, 100),
        _row("A", HistoricalOfficeType.PRESIDENT, 2024, 70, 30),
        _row("B", HistoricalOfficeType.PRESIDENT, 2024, 0, 0),  # no real turnout -> excluded
    ]
    turnout = svc.compute_turnout_baseline(rows)
    assert turnout == {"A": 100}


def test_calibrate_scenario_hits_target_within_tolerance():
    lean = {"A": 0.15, "B": -0.10, "C": 0.02}
    turnout = {"A": 10_000, "B": 50_000, "C": 20_000}
    shares = svc.calibrate_scenario(lean, turnout, 0.51)
    weighted_avg = sum(turnout[f] * shares[f] for f in shares) / sum(turnout.values())
    assert abs(weighted_avg - 0.51) < svc._CALIBRATION_TOLERANCE
    # relative ordering preserved -- the "realistic" part of a uniform swing
    assert shares["A"] > shares["C"] > shares["B"]


def test_calibrate_scenario_dem_target_hits_49_percent_r_share():
    lean = {"A": 0.15, "B": -0.10, "C": 0.02}
    turnout = {"A": 10_000, "B": 50_000, "C": 20_000}
    shares = svc.calibrate_scenario(lean, turnout, 0.49)
    weighted_avg = sum(turnout[f] * shares[f] for f in shares) / sum(turnout.values())
    assert abs(weighted_avg - 0.49) < svc._CALIBRATION_TOLERANCE


def test_calibrate_scenario_extreme_lean_never_crashes_or_exceeds_bounds():
    # A naive linear approach (target + lean, hard-clipped to [0,1]) would
    # send county A to a raw share of 1.11 -- over 100% before calibration
    # even starts. Logit-space must handle this without a math error and
    # without ever reporting an unrealistic >98%/<2% county share, even
    # though a lean this extreme (60 points off the state average, blended
    # across President/Senate/Governor) is far beyond anything real US
    # county data produces. Real-data exact-target-hitting is covered by
    # test_calibrate_scenario_hits_target_within_tolerance and
    # test_calibrate_scenario_dem_target_hits_49_percent_r_share, both using
    # realistic-magnitude leans that never approach these counties' >99.8%
    # pre-clip saturation -- deliberately not asserted here too, since the
    # _MAX_SHARE=0.98 realistic-bounds clip and an exact 51.00% topline are
    # two different guarantees that can only both hold when clipping isn't
    # actually needed, which is the normal (and only realistic) case.
    lean = {"A": 0.60, "B": 0.55, "C": -0.05}
    turnout = {"A": 5_000, "B": 5_000, "C": 90_000}
    shares = svc.calibrate_scenario(lean, turnout, 0.51)
    assert set(shares.keys()) == {"A", "B", "C"}
    for share in shares.values():
        assert svc._MIN_SHARE <= share <= svc._MAX_SHARE
    assert shares["A"] > shares["C"]


def test_calibrate_scenario_only_includes_counties_in_both_inputs():
    lean = {"A": 0.1, "B": 0.2}
    turnout = {"A": 1_000}  # B has no 2024 turnout baseline -> excluded
    shares = svc.calibrate_scenario(lean, turnout, 0.51)
    assert set(shares.keys()) == {"A"}


def test_calibrate_scenario_empty_input_returns_empty():
    assert svc.calibrate_scenario({}, {}, 0.51) == {}
    assert svc.calibrate_scenario({"A": 0.1}, {}, 0.51) == {}


def test_build_vote_counts_sums_to_turnout_total():
    shares = {"A": 0.6, "B": 0.4}
    turnout = {"A": 1001, "B": 2002}
    counts = svc.build_vote_counts(shares, turnout)
    for fips in shares:
        rep, dem = counts[fips]
        assert rep + dem == turnout[fips]
        assert rep >= 0 and dem >= 0
    assert counts["A"][0] == round(1001 * 0.6)
