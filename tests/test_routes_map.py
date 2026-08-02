from datetime import datetime, timezone

from app.api.routes_map import _ballot_preview, _expected_votes_left
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, ResultSnapshot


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


def _ballot_race() -> Race:
    race = Race(id=1, office_id=1, election_type=ElectionType.PRIMARY, party="DEM", election_date=None)
    race.office = Office(state_fips="13", type=OfficeType.GOVERNOR)
    race.candidates = [Candidate(id=1, race_id=1, name="Jane Doe", party="DEM", incumbent=False, withdrawn=False)]
    return race


def test_ballot_preview_includes_projected_votes_left_when_data_exists(monkeypatch):
    monkeypatch.setattr(
        "app.api.routes_map.turnout_service.project_expected_turnout_for_race",
        lambda db, race, year=2022: 123_456,
    )
    result = _ballot_preview(db=None, race=_ballot_race())
    assert result["projected_votes_left"] == 123_456
    assert result["projected_votes_left_year"] == 2022


def test_ballot_preview_omits_projected_votes_left_when_no_data():
    # No monkeypatch: turnout_service genuinely has no data for this
    # unconfigured state/race, so it returns None (not a fabricated number).
    result = _ballot_preview(db=_EmptyTurnoutSession(), race=_ballot_race())
    assert result["projected_votes_left"] is None
    assert result["projected_votes_left_year"] is None


class _EmptyTurnoutSession:
    """A fake Session that returns no rows from any query — exercises the
    real (unmocked) turnout_service code path with genuinely absent data,
    rather than mocking turnout_service itself."""

    def query(self, model):
        return self

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return None

    def all(self):
        return []
