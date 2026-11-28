from app.models.election import CountyVoterRegistration, HistoricalCountyResult, HistoricalOfficeType
from app.services import margin_scenario_service as svc
from datetime import date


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


def _reg(county_fips, registered, dem=None, rep=None):
    return CountyVoterRegistration(
        county_fips=county_fips,
        registered_voters=registered,
        dem_registered_voters=dem,
        rep_registered_voters=rep,
        as_of_date=date(2026, 1, 1),
        source_url="test",
    )


def test_two_party_share_basic():
    assert svc._two_party_share(60, 40) == 0.6
    assert svc._two_party_share(0, 0) is None
    assert svc._two_party_share(None, 40) is None


def test_compute_actual_share_single_group_president_only():
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2024, 70, 30),
        _row("B", HistoricalOfficeType.PRESIDENT, 2024, 30, 70),
    ]
    county_share, state_share = svc.compute_actual_share(rows)
    assert county_share == {"A": 0.7, "B": 0.3}
    assert state_share == 100 / 200


def test_compute_actual_share_averages_president_and_midterm_groups_equally():
    # County A: PRESIDENT share 0.8 (one election), MIDTERM share 0.2 (two
    # elections averaged first) -- if elections were weighted individually
    # rather than by group, the two MIDTERM elections would outweigh the
    # single PRESIDENT one. Equal per-group weighting must average the two
    # *groups* (0.8 and 0.2) to 0.5 instead.
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2024, 80, 20),
        _row("B", HistoricalOfficeType.PRESIDENT, 2024, 20, 80),
        _row("A", HistoricalOfficeType.SENATE, 2022, 20, 80),
        _row("B", HistoricalOfficeType.SENATE, 2022, 80, 20),
        _row("A", HistoricalOfficeType.GOVERNOR, 2022, 20, 80),
        _row("B", HistoricalOfficeType.GOVERNOR, 2022, 80, 20),
    ]
    county_share, _ = svc.compute_actual_share(rows)
    assert abs(county_share["A"] - 0.5) < 1e-9


def test_compute_actual_share_ignores_years_outside_the_two_relevant_cycles():
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2020, 90, 10),  # outside scope -- ignored
        _row("B", HistoricalOfficeType.PRESIDENT, 2020, 10, 90),
        _row("A", HistoricalOfficeType.SENATE, 2018, 90, 10),  # outside scope -- ignored
        _row("B", HistoricalOfficeType.SENATE, 2018, 10, 90),
        _row("A", HistoricalOfficeType.PRESIDENT, 2024, 60, 40),
        _row("B", HistoricalOfficeType.PRESIDENT, 2024, 40, 60),
    ]
    county_share, state_share = svc.compute_actual_share(rows)
    assert county_share == {"A": 0.6, "B": 0.4}
    assert state_share == 100 / 200


def test_compute_actual_share_skips_uncontested_election():
    rows = [
        _row("A", HistoricalOfficeType.GOVERNOR, 2022, 0, 0),  # uncontested / no data -> excluded entirely
        _row("B", HistoricalOfficeType.GOVERNOR, 2022, 0, 0),
        _row("A", HistoricalOfficeType.GOVERNOR, 2022, 55, 45, race_label="special"),
        _row("B", HistoricalOfficeType.GOVERNOR, 2022, 45, 55, race_label="special"),
    ]
    county_share, _ = svc.compute_actual_share(rows)
    assert county_share["A"] == 0.55


def test_compute_actual_share_ignores_unmatched_county_fips():
    rows = [
        _row(None, HistoricalOfficeType.PRESIDENT, 2024, 10, 10),  # unmatched county (e.g. CT crosswalk gap)
        _row("A", HistoricalOfficeType.PRESIDENT, 2024, 60, 40),
    ]
    county_share, _ = svc.compute_actual_share(rows)
    assert set(county_share.keys()) == {"A"}


def test_compute_actual_share_no_relevant_data_returns_none_state_share():
    rows = [_row("A", HistoricalOfficeType.PRESIDENT, 2016, 60, 40)]
    county_share, state_share = svc.compute_actual_share(rows)
    assert county_share == {}
    assert state_share is None


def test_compute_turnout_baseline_only_2024_president():
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2020, 60, 40),
        _row("A", HistoricalOfficeType.SENATE, 2024, 100, 100),
        _row("A", HistoricalOfficeType.PRESIDENT, 2024, 70, 30),
        _row("B", HistoricalOfficeType.PRESIDENT, 2024, 0, 0),  # no real turnout -> excluded
    ]
    turnout = svc.compute_turnout_baseline(rows)
    assert turnout == {"A": 100}


def test_compute_independent_pool_uses_real_breakdown_when_sourced():
    rows = [
        _reg("A", 1000, dem=400, rep=350),  # real breakdown -> 250 independents
    ]
    pool, estimated_fips = svc.compute_independent_pool(rows, national_independent_share=0.3)
    assert pool == {"A": 250}
    assert estimated_fips == set()


def test_compute_independent_pool_falls_back_to_national_share_when_no_party_breakdown():
    rows = [
        _reg("B", 1000, dem=400, rep=None),  # only dem sourced -> real total, estimated split
        _reg("C", 1000),  # no party breakdown at all -> real total, estimated split
    ]
    pool, estimated_fips = svc.compute_independent_pool(rows, national_independent_share=0.35)
    assert pool == {"B": 350, "C": 350}
    assert estimated_fips == {"B", "C"}


def test_compute_independent_pool_missing_row_entirely_has_no_entry():
    # A county absent from `rows` altogether (no CountyVoterRegistration row
    # sourced at all -- e.g. North Dakota, which has no voter registration)
    # simply never appears in the output -- nothing real to estimate from.
    rows = [_reg("A", 1000, dem=400, rep=350)]
    pool, _ = svc.compute_independent_pool(rows, national_independent_share=0.35)
    assert "Z" not in pool


def test_compute_national_fallbacks_uses_real_data_when_available():
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2024, 700, 300, state_fips="06"),  # 1000 pres turnout, 0.70 share
        _row("A", HistoricalOfficeType.SENATE, 2022, 300, 200, state_fips="06"),  # 500 midterm turnout, 0.60 share
    ]
    reg_rows = [_reg("A", 1000, dem=400, rep=350)]  # 250 independents / 1000 = 0.25
    fallbacks = svc.compute_national_fallbacks(rows, reg_rows)
    assert fallbacks["midterm_turnout_ratio"] == 500 / 1000
    assert abs(fallbacks["swing"] - abs(0.70 - 0.60)) < 1e-9
    assert fallbacks["independent_share"] == 0.25


def test_compute_national_fallbacks_defaults_when_no_data_anywhere():
    fallbacks = svc.compute_national_fallbacks([], [])
    assert fallbacks["midterm_turnout_ratio"] == 1.0
    assert fallbacks["swing"] == 0.0
    assert fallbacks["independent_share"] == 0.0


def test_compute_estimated_turnout_uses_states_own_real_ratio():
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2024, 700, 300),  # 1000 pres turnout
        _row("A", HistoricalOfficeType.SENATE, 2022, 300, 200),  # 500 midterm turnout -> ratio 0.5
    ]
    turnout, used_own_data = svc.compute_estimated_turnout(rows, national_midterm_turnout_ratio=0.9)
    assert used_own_data is True
    assert turnout == {"A": 500}  # this state's own real ratio (0.5), not the national fallback (0.9)


def test_compute_estimated_turnout_falls_back_to_national_ratio_without_2022_data():
    rows = [_row("A", HistoricalOfficeType.PRESIDENT, 2024, 700, 300)]  # 1000 pres turnout, no 2022 data at all
    turnout, used_own_data = svc.compute_estimated_turnout(rows, national_midterm_turnout_ratio=0.7)
    assert used_own_data is False
    assert turnout == {"A": 700}  # 1000 * 0.7 national fallback ratio


def test_compute_gap_votes_basic():
    # 1000 total votes, winner has 400 (0.40 share) -> needs to reach 0.51.
    # _compute_gap_votes rounds to a whole vote count, so the resulting
    # share lands close to -- not exactly at -- the target; the tolerance
    # here just needs to cover that single rounding step, not exactness.
    x = svc._compute_gap_votes(0.40, 0.51, 1000)
    total_after = 1000 + x
    assert abs((400 + x) / total_after - 0.51) < 1e-3


def test_compute_gap_votes_already_meets_target_is_zero():
    assert svc._compute_gap_votes(0.55, 0.51, 1000) == 0
    assert svc._compute_gap_votes(0.51, 0.51, 1000) == 0


def test_proportional_allocation_sums_exactly_to_total():
    weights = {"A": 1.0, "B": 2.0, "C": 3.0}
    alloc = svc._proportional_allocation(100, weights)
    assert sum(alloc.values()) == 100
    assert alloc["C"] > alloc["B"] > alloc["A"]


def test_proportional_allocation_zero_total_or_zero_weights():
    assert svc._proportional_allocation(0, {"A": 1.0}) == {"A": 0}
    assert svc._proportional_allocation(100, {"A": 0.0, "B": 0.0}) == {"A": 0, "B": 0}


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *a, **k):
        return self

    def join(self, *a, **k):
        return self

    def all(self):
        return self._rows


class _FakeDB:
    """Minimal stand-in for a Session -- compute_state_scenario only ever
    calls db.query(Model).filter(...).all() (optionally .join() first for
    the voter-registration query), so this just returns the right list."""

    def __init__(self, historical_rows, voter_reg_rows):
        self._historical_rows = historical_rows
        self._voter_reg_rows = voter_reg_rows

    def query(self, model):
        if model is HistoricalCountyResult:
            return _FakeQuery(self._historical_rows)
        return _FakeQuery(self._voter_reg_rows)


def test_compute_state_scenario_no_data_returns_none():
    db = _FakeDB([], [])
    assert svc.compute_state_scenario(db, "06", 0.51) is None


def test_compute_state_scenario_closes_gap_via_independents_then_turnout():
    # Two counties, GOP trailing statewide (40% actual share). Real
    # registered-independent data exists for both counties.
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2024, 4000, 6000),  # 10,000 turnout, 0.40 share
        _row("B", HistoricalOfficeType.PRESIDENT, 2024, 4000, 6000),  # 10,000 turnout, 0.40 share
    ]
    voter_reg = [
        _reg("A", 20_000, dem=8_000, rep=6_000),  # 6,000 independents
        _reg("B", 20_000, dem=8_000, rep=6_000),  # 6,000 independents
    ]
    db = _FakeDB(rows, voter_reg)
    scenario = svc.compute_state_scenario(db, "06", 0.51)
    assert scenario is not None

    total_turnout = 20_000
    gap = svc._compute_gap_votes(0.40, 0.51, total_turnout)
    assert scenario["state_independents_available"] == 12_000
    # Gap should be fully closeable by the real independent pool here (a
    # modest 11-point statewide gap against a sizeable real independent
    # pool) -- turnout picks up only whatever's left, if anything.
    assert scenario["state_independents_needed"] == min(gap, 12_000)
    assert scenario["state_turnout_needed"] == max(0, gap - 12_000)

    # Final county vote totals reflect the real actual baseline plus
    # whatever was allocated to that county.
    for fips in ("A", "B"):
        rep, dem = scenario["county_votes"][fips]
        assert rep + dem >= 10_000  # at least the real actual turnout, plus any added votes
        assert scenario["county_independents_available"][fips] == 6_000


def test_compute_state_scenario_no_independent_data_closes_entirely_via_turnout():
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2024, 4000, 6000),
    ]
    db = _FakeDB(rows, [])  # no CountyVoterRegistration rows at all
    scenario = svc.compute_state_scenario(db, "06", 0.51)
    assert scenario is not None
    assert scenario["state_independents_available"] is None
    assert scenario["state_independents_needed"] is None
    assert scenario["state_turnout_needed"] == svc._compute_gap_votes(0.40, 0.51, 10_000)
    assert scenario["county_independents_needed"]["A"] is None
    assert scenario["county_independents_available"]["A"] is None


def test_compute_state_scenario_already_meets_target_but_no_pool_reports_real_share_unchanged():
    # GOP already at 0.60, clears 0.51 -- this is now the "worst case
    # defection" branch (is_worst_case_defection=True), but with NO real
    # independent-registration data at all to model a defection from, so
    # the real actual baseline is reported honestly unchanged rather than
    # a fabricated swing.
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2024, 6000, 4000),
    ]
    db = _FakeDB(rows, [])
    scenario = svc.compute_state_scenario(db, "06", 0.51)
    assert scenario is not None
    assert scenario["is_worst_case_defection"] is True
    assert scenario["state_turnout_needed"] == 0
    rep, dem = scenario["county_votes"]["A"]
    assert (rep, dem) == (6000, 4000)  # unchanged from the real actual baseline


def test_compute_state_scenario_worst_case_defection_trims_a_blowout_down_to_target():
    # GOP actual share 0.80 (a real blowout) with a real, sizeable
    # independent pool available -- the GOP_51 scenario should model
    # independents defecting away from the GOP until the result is
    # trimmed down to the bare (buffered) target, not left at 0.80.
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2024, 8000, 2000),  # 10,000 turnout, 0.80 share
    ]
    voter_reg = [_reg("A", 20_000, dem=8_000, rep=6_000)]  # 6,000 independents
    db = _FakeDB(rows, voter_reg)
    scenario = svc.compute_state_scenario(db, "06", 0.51)
    assert scenario is not None
    assert scenario["is_worst_case_defection"] is True
    assert scenario["reached_worst_case_target"] is True
    rep, dem = scenario["county_votes"]["A"]
    total = rep + dem
    assert total == 10_000  # same fixed turnout -- votes shifted, not added
    assert abs(rep / total - 0.51) < 1e-3  # trimmed down to (near) the bare target
    assert rep < 8000  # real votes actually moved away from the real actual baseline
    assert dem > 2000
    # independents_needed is NEGATIVE -- defection away, not conversion toward.
    assert scenario["state_independents_needed"] < 0


def test_compute_state_scenario_worst_case_defection_capped_by_insufficient_pool():
    # Same real 0.80 blowout, but the real independent pool is far too
    # small to trim it all the way down to 51% -- the model should use
    # every real independent available and stop there (an honest floor),
    # not force an unreachable number.
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2024, 8000, 2000),  # 10,000 turnout, 0.80 share
    ]
    voter_reg = [_reg("A", 1_000, dem=600, rep=300)]  # only 100 independents -- nowhere near enough
    db = _FakeDB(rows, voter_reg)
    scenario = svc.compute_state_scenario(db, "06", 0.51)
    assert scenario is not None
    assert scenario["is_worst_case_defection"] is True
    assert scenario["reached_worst_case_target"] is False
    rep, dem = scenario["county_votes"]["A"]
    assert rep + dem == 10_000  # still the same fixed turnout
    assert rep == 8000 - 100  # exactly the full (capped) pool defected, no more
    assert scenario["state_independents_needed"] == -100


def test_compute_state_scenario_dem_scenario_targets_dem_49_rep_share():
    # DEM_51 scenario == target Republican share 0.49 (i.e. Democrat gets 51%).
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2024, 6000, 4000),  # GOP actual 0.60 -- DEM needs to flip this
    ]
    db = _FakeDB(rows, [])
    scenario = svc.compute_state_scenario(db, "06", 0.49)
    assert scenario is not None
    assert scenario["state_turnout_needed"] > 0
    rep, dem = scenario["county_votes"]["A"]
    assert dem > 4000  # the added votes went to the Democrat, not the Republican
    assert rep == 6000


def test_compute_state_scenario_scales_turnout_down_using_states_own_2022_data():
    # 2024 pres turnout 10,000; 2022 midterm turnout 6,000 -> this state's
    # own real ratio 0.6, NOT the bare 2024 number, backs the scenario.
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2024, 4000, 6000),
        _row("A", HistoricalOfficeType.SENATE, 2022, 2400, 3600),  # same 0.40 share, 6,000 turnout
    ]
    db = _FakeDB(rows, [])
    scenario = svc.compute_state_scenario(db, "06", 0.51)
    assert scenario is not None
    assert scenario["used_own_turnout_data"] is True
    rep, dem = scenario["county_votes"]["A"]
    assert rep + dem == 6000 + scenario["state_turnout_needed"]  # scaled-down baseline, not 10,000


def test_compute_state_scenario_applies_independent_wave_swing_buffer():
    # Real 2022 midterm share (0.60) vs real 2024 presidential share (0.40)
    # for the SAME state -- a real 20-point swing. The GOP_51 scenario
    # should therefore target noticeably more than a bare 51%, since half
    # that real swing is added as a buffer (module docstring point 3a).
    rows = [
        _row("A", HistoricalOfficeType.PRESIDENT, 2024, 4000, 6000),  # 0.40 share
        _row("A", HistoricalOfficeType.SENATE, 2022, 6000, 4000),  # 0.60 share, same 10,000 turnout
    ]
    db = _FakeDB(rows, [])
    scenario = svc.compute_state_scenario(db, "06", 0.51)
    assert scenario is not None
    assert scenario["used_own_swing_data"] is True
    assert abs(scenario["swing_buffer"] - 0.20) < 1e-9

    # Compare against the SAME state with no 2022 data at all (no swing
    # signal, no buffer) -- the buffered scenario must need strictly more
    # net votes to reach its own padded target than the unbuffered one.
    rows_no_midterm = [_row("A", HistoricalOfficeType.PRESIDENT, 2024, 4000, 6000)]
    db_no_midterm = _FakeDB(rows_no_midterm, [])
    baseline_scenario = svc.compute_state_scenario(db_no_midterm, "06", 0.51)
    total_needed = scenario["state_turnout_needed"] + (scenario["state_independents_needed"] or 0)
    baseline_needed = baseline_scenario["state_turnout_needed"] + (baseline_scenario["state_independents_needed"] or 0)
    assert total_needed > baseline_needed


def test_compute_state_scenario_estimates_independents_without_party_breakdown():
    rows = [_row("A", HistoricalOfficeType.PRESIDENT, 2024, 4000, 6000)]
    voter_reg = [_reg("A", 20_000)]  # real total, no real dem/rep breakdown sourced
    db = _FakeDB(rows, voter_reg)
    national_fallbacks = {"midterm_turnout_ratio": 1.0, "swing": 0.0, "independent_share": 0.3}
    scenario = svc.compute_state_scenario(db, "06", 0.51, national_fallbacks)
    assert scenario is not None
    assert scenario["used_estimated_independents"] is True
    assert scenario["state_independents_available"] == 6_000  # 20,000 * 0.3 real national-average share
