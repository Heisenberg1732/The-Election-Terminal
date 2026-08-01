from datetime import datetime, timezone

from app.api.routes_map import _expected_votes_left
from app.models.election import ResultSnapshot


def _snap(votes: int | None) -> ResultSnapshot:
    return ResultSnapshot(
        race_id=1, county_fips=None, candidate_id=1, votes=votes, vote_pct=None,
        pct_reporting=0.0, timestamp=datetime.now(timezone.utc), is_final=False,
    )


def test_final_race_has_zero_expected_votes_left_regardless_of_pct_reporting():
    snaps = [_snap(1000), _snap(900)]
    assert _expected_votes_left(snaps, is_final=True, pct_reporting=0.8) == 0


def test_full_pct_reporting_has_zero_expected_votes_left_even_if_not_flagged_final():
    snaps = [_snap(1000), _snap(900)]
    assert _expected_votes_left(snaps, is_final=False, pct_reporting=1.0) == 0


def test_no_pct_reporting_data_is_unavailable_not_a_fabricated_number():
    snaps = [_snap(1000), _snap(900)]
    assert _expected_votes_left(snaps, is_final=False, pct_reporting=None) is None
    assert _expected_votes_left(snaps, is_final=False, pct_reporting=0.0) is None


def test_no_votes_counted_yet_is_unavailable_even_with_a_pct_reporting_value():
    # e.g. a stale/bad snapshot with reporting % but no vote counts at all
    snaps = [_snap(None), _snap(None)]
    assert _expected_votes_left(snaps, is_final=False, pct_reporting=0.5) is None


def test_partial_reporting_computes_a_real_estimate():
    # 900 votes counted at 60% precincts reporting -> expect ~600 more
    snaps = [_snap(600), _snap(300)]
    result = _expected_votes_left(snaps, is_final=False, pct_reporting=0.6)
    assert result == round(900 * (1 - 0.6) / 0.6)
    assert result == 600
