"""Exact-share calibration: totals, bounded shares, symmetry, and missing data."""
import math

import pytest

from app.services import margin_scenario_service as svc
from ingestion.compute_margin_scenarios import _description


@pytest.mark.parametrize("target", [.49, .51])
@pytest.mark.parametrize("counts", [{"a": 11, "b": 29, "c": 47}, {"a": 10003, "b": 23451, "c": 98123}])
def test_rounding_reconciles_to_half_a_vote_and_preserves_turnout(target, counts):
    votes = svc.calibrate_fixed_turnout({"a": .01, "b": .45, "c": .95}, counts, target)
    total = sum(counts.values())
    assert sum(r for r, d in votes.values()) == math.floor(target * total + .5)
    assert abs(sum(r for r, d in votes.values()) / total - target) <= .5 / total + 1e-12
    assert all(r >= 0 and d >= 0 and r + d == counts[k] for k, (r, d) in votes.items())


def test_heterogeneous_geography_survives_and_both_scenarios_share_the_same_electorate():
    shares = {"rural": .8, "suburb": .55, "city": .2}
    turnout = {k: 100000 for k in shares}
    for target in [.49, .51]:
        votes = svc.calibrate_fixed_turnout(shares, turnout, target)
        assert votes["rural"][0] > votes["suburb"][0] > votes["city"][0]
    a = svc.calibrate_fixed_turnout(shares, turnout, .51)
    b = svc.calibrate_fixed_turnout({k: 1-p for k, p in shares.items()}, turnout, .49)
    assert max(abs(a[k][0] - b[k][1]) for k in shares) <= 1


def test_endpoints_and_missing_geography_are_handled_without_inventing_units():
    votes = svc.calibrate_fixed_turnout({"a": 0, "b": 1, "unsourced": .5}, {"a": 100, "b": 100}, .51)
    assert set(votes) == {"a", "b"}
    assert sum(r for r, d in votes.values()) == 102
    assert svc.calibrate_fixed_turnout({}, {}, .51) == {}
    with pytest.raises(ValueError):
        svc.calibrate_fixed_turnout({"a": float("nan")}, {"a": 100}, .51)


def test_published_model_has_no_buffer_or_fictitious_independent_conversions(monkeypatch):
    from app.models.election import HistoricalCountyResult, HistoricalOfficeType
    rows = [HistoricalCountyResult(county_fips="a", year=2024, office_type=HistoricalOfficeType.PRESIDENT,
                                  rep_votes=8000, dem_votes=2000, other_votes=0, source_url="test")]
    monkeypatch.setattr(svc, "fetch_historical_rows", lambda db, state: rows)
    scenario = svc.compute_close_state_scenario(None, "48", .51, {"midterm_turnout_ratio": .7})
    assert scenario["county_votes"]["a"] == (3570, 3430)
    assert scenario["swing_buffer"] == 0 and scenario["state_turnout_needed"] == 0
    assert scenario["state_independents_needed"] is None
    assert "not a forecast" in _description("Republican", .51, scenario)


def test_alaska_party_geography_uses_presidential_shares_not_incomparable_midterm_ratios(monkeypatch):
    from app.models.election import HistoricalCountyResult, HistoricalOfficeType
    rows = []
    for unit, year, office, rep, dem in [("a", 2024, "PRESIDENT", 8000, 2000), ("b", 2024, "PRESIDENT", 2000, 8000),
                                        ("a", 2022, "SENATE", 60, 5940), ("b", 2022, "SENATE", 5940, 60)]:
        rows.append(HistoricalCountyResult(county_fips=unit, year=year, office_type=HistoricalOfficeType[office],
                                           rep_votes=rep, dem_votes=dem, other_votes=0, source_url="test"))
    monkeypatch.setattr(svc, "fetch_ak_district_historical_rows", lambda db: rows)
    result = svc.compute_close_state_scenario(None, "02", .51, {"midterm_turnout_ratio": .7})
    assert result["uses_ak_presidential_baseline"] and result["used_own_turnout_data"]
    assert result["county_votes"]["a"][0] > result["county_votes"]["b"][0]
    assert sum(r for r, d in result["county_votes"].values()) == 6120
