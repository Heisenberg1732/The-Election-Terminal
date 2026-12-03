from datetime import datetime, timedelta, timezone

import pytest

from app.api.routes_map import (
    _apportioned_county_votes_left,
    _ballot_preview,
    _ca_extended_vbm_expected_votes_left,
    _extended_count_expected_votes_left,
    _pct_reporting_from_expected_total,
    _precinct_ratio_votes_left,
    _race_level_expected_votes_left,
    _rcv_summary,
    _relevance_sort_key,
    _round_summary,
    _sorted_candidates,
    _synthesize_statewide_from_snapshots,
    _wa_extended_count_expected_votes_left,
)
from app.services.washington_client import BallotReturnStats
from app.models.election import (
    Candidate, ElectionType, HistoricalCountyResult, HistoricalOfficeType, Office, OfficeType, Race,
    ResultSnapshot, State,
)
from app.services import nbc_call_service


def _snap(votes: int | None) -> ResultSnapshot:
    return ResultSnapshot(
        race_id=1, county_fips=None, candidate_id=1, votes=votes, vote_pct=None,
        pct_reporting=0.0, timestamp=datetime.now(timezone.utc), is_final=False,
    )


def test_final_race_has_zero_precinct_ratio_votes_left_regardless_of_pct_reporting():
    snaps = [_snap(1000), _snap(900)]
    assert _precinct_ratio_votes_left(snaps, is_final=True, pct_reporting=0.8) == 0


def test_full_pct_reporting_has_zero_precinct_ratio_votes_left_even_if_not_flagged_final():
    snaps = [_snap(1000), _snap(900)]
    assert _precinct_ratio_votes_left(snaps, is_final=False, pct_reporting=1.0) == 0


# ---------- _ak_extended_absentee_expected_votes_left ----------
#
# The real implementation (and its own tests) now live in
# tests/test_race_calling_service.py -- see race_calling_service.py's own
# docstring on why this moved (2026-08-22): this app's own clinch decisions
# needed the exact same correction routes_map.py's "expected votes left"
# display already used, so both read one shared, non-drifting source
# instead of two independent copies. routes_map._ak_extended_absentee_
# expected_votes_left below is kept only as a thin delegating wrapper (see
# the _extended_count_expected_votes_left tests further down, which still
# correctly monkeypatch that wrapper's own name).

def _ak_race(office_type=OfficeType.SENATE) -> Race:
    race = Race(id=1, office_id=1, election_type=ElectionType.PRIMARY, party=None, election_date=None)
    race.office = Office(state_fips="02", type=office_type)
    return race


# ---------- _ca_extended_vbm_expected_votes_left / _extended_count_expected_votes_left ----------
#
# Real regression this guards (2026-08-21): California Elections Code 3020
# gives real Vote-By-Mail ballots a 7-day post-Election-Day count window
# (E+7) -- the same kind of live precinct-ratio blind spot as Alaska's,
# fixed the same way (a real, live, state-published "ballots outstanding"
# figure) rather than a static historical guess.

def _ca_race(office_type=OfficeType.HOUSE) -> Race:
    race = Race(id=1, office_id=1, election_type=ElectionType.GENERAL, party=None, election_date=None)
    race.office = Office(state_fips="06", type=office_type)
    return race


def test_ca_extended_vbm_returns_none_for_non_california_race():
    race = Race(id=1, office_id=1, election_type=ElectionType.GENERAL, party=None, election_date=None)
    race.office = Office(state_fips="12", type=OfficeType.HOUSE)
    assert _ca_extended_vbm_expected_votes_left(race, live_estimate=10) is None


def test_ca_extended_vbm_returns_none_when_live_page_has_no_data(monkeypatch):
    # The real Unprocessed Ballots Status page is currently serving a
    # different California election entirely -- a real, disclosed
    # possibility, never a reason to fall back to a guess.
    monkeypatch.setattr("app.api.routes_map._ca_outstanding_ballots", lambda: None)
    race = _ca_race()
    assert _ca_extended_vbm_expected_votes_left(race, live_estimate=10) is None


def test_ca_extended_vbm_adds_real_outstanding_ballots_to_the_live_estimate(monkeypatch):
    monkeypatch.setattr("app.api.routes_map._ca_outstanding_ballots", lambda: 2)
    race = _ca_race()
    assert _ca_extended_vbm_expected_votes_left(race, live_estimate=996) == 998


def test_ca_extended_vbm_returns_none_when_no_ballots_outstanding(monkeypatch):
    monkeypatch.setattr("app.api.routes_map._ca_outstanding_ballots", lambda: 0)
    race = _ca_race()
    assert _ca_extended_vbm_expected_votes_left(race, live_estimate=996) is None


def test_extended_count_expected_votes_left_tries_alaska_before_california(monkeypatch):
    # Alaska's own override taking effect must short-circuit before
    # California's is even consulted.
    monkeypatch.setattr(
        "app.api.routes_map._ak_extended_absentee_expected_votes_left", lambda db, race, t, l: 12345
    )
    race = _ak_race()
    assert _extended_count_expected_votes_left(db=None, race=race, total_votes_so_far=0, live_estimate=0) == 12345


def test_extended_count_expected_votes_left_falls_through_to_california(monkeypatch):
    monkeypatch.setattr(
        "app.api.routes_map._ak_extended_absentee_expected_votes_left", lambda db, race, t, l: None
    )
    monkeypatch.setattr("app.api.routes_map._ca_outstanding_ballots", lambda: 2)
    race = _ca_race()
    result = _extended_count_expected_votes_left(db=None, race=race, total_votes_so_far=0, live_estimate=996)
    assert result == 998


# ---------- _wa_extended_count_expected_votes_left ----------
#
# Real regression this guards (2026-08-21): Washington is an all-mail
# state with no meaningful "precincts reporting" concept, so
# _precinct_ratio_votes_left has almost no real signal there. Fixed the
# same way as Alaska/California -- a real, live, state-published figure
# (sos.wa.gov's own Power BI "# Accepted" ballots-in-the-pipeline count)
# rather than a static historical guess. See washington_client.py's module
# docstring for why # Accepted specifically (not # TotalReturned or
# VotersInElection, either of which would overstate remaining votes the
# same way Florida's "Not Yet Returned" figure would have).
#
# A second real regression this guards (also 2026-08-21, caught via a live
# spot-check before shipping): the dashboard's Accepted figure is a
# STATEWIDE aggregate with no real per-district breakdown. Netting it
# against a single congressional district's votes-so-far (this app's only
# currently-tracked WA races are all single-district House races) produced
# a wildly wrong ~1.68M "expected votes left" for one district. Restricted
# to real statewide offices only (Senate/Governor) -- see
# _WA_EXTENDED_COUNT_OFFICE_TYPES's own comment in routes_map.py.

def _wa_race(office_type=OfficeType.SENATE) -> Race:
    race = Race(id=1, office_id=1, election_type=ElectionType.PRIMARY, party=None, election_date=None)
    race.office = Office(state_fips="53", type=office_type)
    return race


def test_wa_extended_count_returns_none_for_non_washington_race():
    race = Race(id=1, office_id=1, election_type=ElectionType.PRIMARY, party=None, election_date=None)
    race.office = Office(state_fips="12", type=OfficeType.SENATE)
    assert _wa_extended_count_expected_votes_left(race, total_votes_so_far=100, live_estimate=10) is None


def test_wa_extended_count_returns_none_for_house_district_races(monkeypatch):
    # This app's only tracked WA races are single-congressional-district
    # House races -- the dashboard's Accepted figure is statewide-only and
    # has no safe per-district breakdown, so House must never fire this.
    monkeypatch.setattr(
        "app.api.routes_map._wa_ballot_return_stats",
        lambda: BallotReturnStats(total_returned=1919353, accepted=1892281, challenged=27072),
    )
    race = _wa_race(office_type=OfficeType.HOUSE)
    result = _wa_extended_count_expected_votes_left(race, total_votes_so_far=1800000, live_estimate=996)
    assert result is None


def test_wa_extended_count_returns_none_when_dashboard_unreachable(monkeypatch):
    monkeypatch.setattr("app.api.routes_map._wa_ballot_return_stats", lambda: None)
    race = _wa_race()
    assert _wa_extended_count_expected_votes_left(race, total_votes_so_far=100, live_estimate=10) is None


def test_wa_extended_count_adds_real_accepted_pipeline_ballots_to_the_live_estimate(monkeypatch):
    # Real, confirmed live figures (2026-08-21): 1,892,281 real accepted
    # ballots statewide vs. some smaller total already reflected in this
    # app's own live county results feed for one race.
    monkeypatch.setattr(
        "app.api.routes_map._wa_ballot_return_stats",
        lambda: BallotReturnStats(total_returned=1919353, accepted=1892281, challenged=27072),
    )
    race = _wa_race()
    result = _wa_extended_count_expected_votes_left(race, total_votes_so_far=1800000, live_estimate=996)
    assert result == 996 + (1892281 - 1800000)


def test_wa_extended_count_returns_none_when_accepted_not_ahead_of_votes_so_far(monkeypatch):
    # If the live results feed already reflects at least as many votes as
    # the statewide Accepted figure, there's nothing real to add.
    monkeypatch.setattr(
        "app.api.routes_map._wa_ballot_return_stats",
        lambda: BallotReturnStats(total_returned=1919353, accepted=1892281, challenged=27072),
    )
    race = _wa_race()
    result = _wa_extended_count_expected_votes_left(race, total_votes_so_far=1892281, live_estimate=996)
    assert result is None


def test_extended_count_expected_votes_left_falls_through_to_washington(monkeypatch):
    monkeypatch.setattr(
        "app.api.routes_map._ak_extended_absentee_expected_votes_left", lambda db, race, t, l: None
    )
    monkeypatch.setattr("app.api.routes_map._ca_extended_vbm_expected_votes_left", lambda race, l: None)
    monkeypatch.setattr(
        "app.api.routes_map._wa_ballot_return_stats",
        lambda: BallotReturnStats(total_returned=1919353, accepted=1892281, challenged=27072),
    )
    race = _wa_race()
    result = _extended_count_expected_votes_left(db=None, race=race, total_votes_so_far=1800000, live_estimate=996)
    assert result == 996 + (1892281 - 1800000)


class _NoRowsSession:
    """Minimal db stand-in for _round_summary's non-AP-style (PRIMARY)
    path -- every query resolves to "nothing found" so the blanket-primary
    advance-projection block (db.query(State)...) harmlessly no-ops."""

    def query(self, model):
        return self

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return None

    def all(self):
        return []


def test_round_summary_surfaces_ak_expected_votes_left_with_no_year_or_precinct_ratio_in_response(monkeypatch):
    # The response only ever exposes "expected_votes_left" -- no separate
    # live precinct-ratio figure, and no source-year field (kept simple
    # for the reader; the baseline year is disclosed in code/docs instead,
    # not surfaced in the API/UI).
    monkeypatch.setattr(
        "app.api.routes_map._ak_extended_absentee_expected_votes_left",
        lambda db, race, total_votes_so_far, live_estimate: 55777,
    )
    race = _ak_race()
    race.election_date = None
    race.call_basis = None
    race.candidates = [
        Candidate(id=1, race_id=1, name="A", party="REP", withdrawn=False),
        Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False),
    ]
    snaps = [
        ResultSnapshot(
            race_id=1, county_fips=None, candidate_id=1, votes=63891, vote_pct=None,
            pct_reporting=0.9926, timestamp=datetime.now(timezone.utc), is_final=False,
        ),
        ResultSnapshot(
            race_id=1, county_fips=None, candidate_id=2, votes=56756, vote_pct=None,
            pct_reporting=0.9926, timestamp=datetime.now(timezone.utc), is_final=False,
        ),
    ]
    snaps[0].candidate = race.candidates[0]
    snaps[1].candidate = race.candidates[1]

    result = _round_summary(_NoRowsSession(), race, snaps)
    assert result["expected_votes_left"] == 55777
    assert "precinct_ratio_votes_left" not in result
    assert "expected_votes_left_year" not in result


# ---------- _pct_reporting_from_expected_total ----------

def test_pct_reporting_from_expected_total_computes_real_ratio():
    assert _pct_reporting_from_expected_total(total_votes_so_far=132849, expected_votes_left=55777) == \
        132849 / (132849 + 55777)


def test_pct_reporting_from_expected_total_never_exceeds_one():
    assert _pct_reporting_from_expected_total(total_votes_so_far=100, expected_votes_left=0) == 1.0


def test_pct_reporting_from_expected_total_returns_zero_for_no_votes():
    assert _pct_reporting_from_expected_total(total_votes_so_far=0, expected_votes_left=0) == 0.0


def test_round_summary_overrides_the_misleading_reporting_bar_percentage_for_ak(monkeypatch):
    # Real regression this guards: the green reporting bar renders directly
    # off pct_reporting -- once a real, better completion estimate exists
    # (expected_votes_left), the misleadingly-high raw precinct-ratio
    # (0.9926 here) must not keep being shown as "99% reporting".
    monkeypatch.setattr(
        "app.api.routes_map._ak_extended_absentee_expected_votes_left",
        lambda db, race, total_votes_so_far, live_estimate: 55777,
    )
    race = _ak_race()
    race.election_date = None
    race.call_basis = None
    race.candidates = [
        Candidate(id=1, race_id=1, name="A", party="REP", withdrawn=False),
        Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False),
    ]
    snaps = [
        ResultSnapshot(
            race_id=1, county_fips=None, candidate_id=1, votes=63891, vote_pct=None,
            pct_reporting=0.9926, timestamp=datetime.now(timezone.utc), is_final=False,
        ),
        ResultSnapshot(
            race_id=1, county_fips=None, candidate_id=2, votes=56756, vote_pct=None,
            pct_reporting=0.9926, timestamp=datetime.now(timezone.utc), is_final=False,
        ),
    ]
    snaps[0].candidate = race.candidates[0]
    snaps[1].candidate = race.candidates[1]

    result = _round_summary(_NoRowsSession(), race, snaps)
    total_votes = 63891 + 56756
    assert result["pct_reporting"] == pytest.approx(total_votes / (total_votes + 55777))
    assert result["pct_reporting"] < 0.9926


def test_round_summary_falls_back_to_plain_precinct_ratio_when_no_state_override_applies():
    # Real regression this guards: for every state without a real
    # state-specific extended-count override (AK/CA/WA -- the vast
    # majority of races), _extended_count_expected_votes_left correctly
    # returns None, but that must not mean expected_votes_left silently
    # disappears from the response -- the plain, real precinct-ratio
    # estimate (already computed either way) belongs in the response, not
    # discarded just because no override happened to fire.
    race = _primary_race(state_fips="19")  # Iowa -- no AK/CA/WA override
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    snaps = [_snap_for_call(a, 600, 0.6), _snap_for_call(b, 300, 0.6)]
    result = _round_summary(_EmptyTurnoutSession(), race, snaps)
    assert result["expected_votes_left"] == round(900 * (1 - 0.6) / 0.6)
    assert result["expected_votes_left"] == 600
    # No override fired, so pct_reporting stays the race's own real reported figure.
    assert result["pct_reporting"] == 0.6


def test_rcv_summary_falls_back_to_plain_precinct_ratio_when_no_state_override_applies():
    # Same real regression as _round_summary's identical guard above, for
    # the ranked-choice-tabulation summary's own parallel copy of this logic.
    race = _primary_race(state_fips="23")  # Maine -- no AK/CA/WA override
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    snaps = [
        ResultSnapshot(
            race_id=1, county_fips=None, candidate_id=1, votes=600, vote_pct=0.6, round_number=1,
            pct_reporting=0.6, timestamp=datetime.now(timezone.utc), is_final=False,
        ),
        ResultSnapshot(
            race_id=1, county_fips=None, candidate_id=2, votes=300, vote_pct=0.3, round_number=1,
            pct_reporting=0.6, timestamp=datetime.now(timezone.utc), is_final=False,
        ),
    ]
    snaps[0].candidate = a
    snaps[1].candidate = b
    result = _rcv_summary(_EmptyTurnoutSession(), race, snaps)
    assert result["expected_votes_left"] == round(900 * (1 - 0.6) / 0.6)
    assert result["pct_reporting"] == 0.6


def test_rcv_summary_ignores_a_round_number_none_snapshot_instead_of_crashing():
    # Real, confirmed crash (2026-08-22, Maine's real RCV primaries): a
    # separately-sourced "certified overall winner" ResultSnapshot with no
    # round_number of its own (round_number=None) sits alongside the real
    # per-round rows in every RCV race's full statewide snapshot set --
    # sorting round numbers with a bare None mixed into real ints raised
    # TypeError and 500'd the results endpoint outright for every real RCV
    # race, not just this one.
    race = _primary_race(state_fips="23")  # Maine
    a = Candidate(id=1, race_id=1, name="A", party="REP", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="REP", withdrawn=False)
    now = datetime.now(timezone.utc)
    snaps = [
        ResultSnapshot(
            race_id=1, county_fips=None, candidate_id=1, votes=600, vote_pct=0.6, round_number=1,
            pct_reporting=0.9, timestamp=now, is_final=True,
        ),
        ResultSnapshot(
            race_id=1, county_fips=None, candidate_id=2, votes=400, vote_pct=0.4, round_number=1,
            pct_reporting=0.9, timestamp=now, is_final=True,
        ),
        # The real-world round_number=None row -- no real round of its own.
        ResultSnapshot(
            race_id=1, county_fips=None, candidate_id=1, votes=None, vote_pct=0.6, round_number=None,
            pct_reporting=0.9, timestamp=now, is_final=True,
        ),
    ]
    for s in snaps:
        s.candidate = a if s.candidate_id == 1 else b
    result = _rcv_summary(_EmptyTurnoutSession(), race, snaps)
    assert len(result["rounds"]) == 1
    assert result["rounds"][0]["round"] == 1


def test_rcv_summary_returns_only_first_and_final_round():
    # User-directed standing rule (2026-08-22): a full round-by-round RCV
    # tabulation can run many rounds deep -- only the opening standings and
    # the actual outcome matter for an at-a-glance results view, so the
    # backend itself only ever returns two rounds, never the full sequence.
    race = _primary_race(state_fips="23")  # Maine
    names = ["A", "B", "C", "D", "E"]
    candidates = {n: Candidate(id=i + 1, race_id=1, name=n, party="REP", withdrawn=False) for i, n in enumerate(names)}
    now = datetime.now(timezone.utc)

    def snap(name, round_number, votes):
        s = ResultSnapshot(
            race_id=1, county_fips=None, candidate_id=candidates[name].id, votes=votes, vote_pct=None,
            round_number=round_number, pct_reporting=1.0, timestamp=now, is_final=True,
        )
        s.candidate = candidates[name]
        return s

    snaps = [
        # Round 1: all five candidates.
        snap("A", 1, 40), snap("B", 1, 25), snap("C", 1, 20), snap("D", 1, 10), snap("E", 1, 5),
        # Round 2: E eliminated.
        snap("A", 2, 42), snap("B", 2, 27), snap("C", 2, 21), snap("D", 2, 10),
        # Round 3: D eliminated.
        snap("A", 3, 46), snap("B", 3, 30), snap("C", 3, 24),
        # Round 4: C eliminated.
        snap("A", 4, 53), snap("B", 4, 47),
        # Round 5 (final): A wins outright.
        snap("A", 5, 58), snap("B", 5, 42),
    ]
    result = _rcv_summary(_EmptyTurnoutSession(), race, snaps)

    assert [r["round"] for r in result["rounds"]] == [1, 5]
    assert result["rounds_skipped"] == 3
    # The first round's own eliminated field is recomputed against the
    # FINAL round (everyone who didn't survive to round 5), not round 2 --
    # showing "eliminated between round 1 and 2" would be a strange, partial
    # fact once round 2 itself is never displayed.
    assert result["rounds"][0]["eliminated"] == ["C", "D", "E"]
    assert result["rounds"][1]["eliminated"] is None


def test_rcv_summary_no_rounds_skipped_when_two_or_fewer_rounds():
    race = _primary_race(state_fips="23")
    a = Candidate(id=1, race_id=1, name="A", party="REP", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="REP", withdrawn=False)
    now = datetime.now(timezone.utc)
    snaps = [
        ResultSnapshot(
            race_id=1, county_fips=None, candidate_id=1, votes=60, vote_pct=None,
            round_number=1, pct_reporting=1.0, timestamp=now, is_final=True,
        ),
        ResultSnapshot(
            race_id=1, county_fips=None, candidate_id=2, votes=40, vote_pct=None,
            round_number=1, pct_reporting=1.0, timestamp=now, is_final=True,
        ),
    ]
    snaps[0].candidate = a
    snaps[1].candidate = b
    result = _rcv_summary(_EmptyTurnoutSession(), race, snaps)
    assert [r["round"] for r in result["rounds"]] == [1]
    assert result["rounds_skipped"] == 0


def test_no_pct_reporting_data_is_unavailable_not_a_fabricated_number():
    snaps = [_snap(1000), _snap(900)]
    assert _precinct_ratio_votes_left(snaps, is_final=False, pct_reporting=None) is None
    assert _precinct_ratio_votes_left(snaps, is_final=False, pct_reporting=0.0) is None


def test_no_votes_counted_yet_is_unavailable_even_with_a_pct_reporting_value():
    # e.g. a stale/bad snapshot with reporting % but no vote counts at all
    snaps = [_snap(None), _snap(None)]
    assert _precinct_ratio_votes_left(snaps, is_final=False, pct_reporting=0.5) is None


def test_partial_reporting_computes_a_real_estimate():
    # 900 votes counted at 60% precincts reporting -> expect ~600 more
    snaps = [_snap(600), _snap(300)]
    result = _precinct_ratio_votes_left(snaps, is_final=False, pct_reporting=0.6)
    assert result == round(900 * (1 - 0.6) / 0.6)
    assert result == 600


# ---------- _apportioned_county_votes_left ----------
#
# Real regression this guards (2026-08-21): Wyoming's real per-county
# reporting field is a STATEWIDE "Counties Reporting: N of 23" count (not a
# per-county completion ratio), so _precinct_ratio_votes_left can never
# compute anything for any WY county even when real per-county vote totals
# exist -- same class of gap as Alaska's broken per-precinct Reporting_flag,
# just from a different real cause. This is the generic (state-agnostic)
# fallback: splitting the race's own real, already-computed expected-votes-
# left figure across counties proportional to real current vote share.

def test_apportioned_county_votes_left_splits_proportionally_to_vote_share():
    # Race-level total of 1000, this county has 30% of real votes so far.
    assert _apportioned_county_votes_left(1000, county_votes_so_far=300, statewide_votes_so_far=1000) == 300


def test_apportioned_county_votes_left_none_with_no_race_level_figure():
    assert _apportioned_county_votes_left(None, county_votes_so_far=300, statewide_votes_so_far=1000) is None


def test_apportioned_county_votes_left_zero_when_race_level_figure_is_a_real_zero():
    # A real race-level total of exactly 0 (the race's own statewide
    # pct_reporting already at 100%, or genuinely final) is a confident
    # "nothing left" signal, not a missing one -- every county gets 0, not
    # None (never conflate "we know it's zero" with "we don't know").
    assert _apportioned_county_votes_left(0, county_votes_so_far=300, statewide_votes_so_far=1000) == 0


def test_apportioned_county_votes_left_none_when_no_real_statewide_votes_at_all():
    assert _apportioned_county_votes_left(1000, county_votes_so_far=0, statewide_votes_so_far=0) is None


# ---------- _race_level_expected_votes_left ----------

def test_race_level_expected_votes_left_uses_plain_precinct_ratio_when_no_override_applies():
    race = _primary_race(state_fips="19")  # Iowa -- no AK/CA/WA override
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    latest = [_snap_for_call(a, 600, 0.6), _snap_for_call(b, 300, 0.6)]
    votes_left, pct_reporting = _race_level_expected_votes_left(
        _EmptyTurnoutSession(), race, latest, is_final=False, pct_reporting=0.6
    )
    assert votes_left == round(900 * (1 - 0.6) / 0.6)
    assert pct_reporting == 0.6  # unchanged -- no override fired


def test_race_level_expected_votes_left_none_when_final():
    race = _primary_race(state_fips="19")
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    latest = [_snap_for_call(a, 600, 1.0, is_final=True)]
    votes_left, pct_reporting = _race_level_expected_votes_left(
        _EmptyTurnoutSession(), race, latest, is_final=True, pct_reporting=1.0
    )
    assert votes_left is None
    assert pct_reporting == 1.0


def test_race_level_expected_votes_left_forces_pct_reporting_to_one_when_final():
    # Real regression this guards (2026-08-22): a race whose statewide
    # snapshots are all is_final=True but whose raw pct_reporting field is
    # still whatever the source's LAST pull happened to read (e.g. Oregon's
    # 2026 primaries, backfilled once from a historical source and never
    # live-polled again -- see race_calling_service.reconcile_status_from_
    # sourced_results) must never display that stale, sub-100% figure next
    # to a "FINAL" label. A certified/final result has, by definition,
    # nothing left outstanding -- 1.0 is the only honest number here,
    # regardless of what the raw field says.
    race = _primary_race(state_fips="19")
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    latest = [_snap_for_call(a, 600, 0.863, is_final=True)]
    votes_left, pct_reporting = _race_level_expected_votes_left(
        _EmptyTurnoutSession(), race, latest, is_final=True, pct_reporting=0.863
    )
    assert votes_left is None
    assert pct_reporting == 1.0


def _ballot_race() -> Race:
    race = Race(id=1, office_id=1, election_type=ElectionType.PRIMARY, party="DEM", election_date=None)
    race.office = Office(state_fips="13", type=OfficeType.GOVERNOR)
    race.candidates = [Candidate(id=1, race_id=1, name="Jane Doe", party="DEM", incumbent=False, withdrawn=False)]
    return race


def test_ballot_preview_includes_expected_votes_left_when_data_exists(monkeypatch):
    monkeypatch.setattr(
        "app.api.routes_map.turnout_service.project_expected_turnout_for_race",
        lambda db, race, year=2022: 123_456,
    )
    result = _ballot_preview(db=_EmptyTurnoutSession(), race=_ballot_race())
    assert result["expected_votes_left"] == 123_456
    assert "expected_votes_left_year" not in result


def test_ballot_preview_polls_closed_defaults_false():
    result = _ballot_preview(db=_EmptyTurnoutSession(), race=_ballot_race())
    assert result["polls_closed"] is False
    assert result["no_votes_yet"] is True


def test_ballot_preview_polls_closed_true_when_requested():
    # See race_results' own "polls have closed, no live-feed results at all
    # yet" branch (e.g. Wyoming) — same real candidate roster as the
    # UPCOMING case, but flagged so the frontend doesn't say "before
    # Election Day" about a race that's already happened.
    result = _ballot_preview(db=_EmptyTurnoutSession(), race=_ballot_race(), polls_closed=True)
    assert result["polls_closed"] is True
    assert result["no_votes_yet"] is True


def test_ballot_preview_omits_expected_votes_left_when_no_data():
    # No monkeypatch: turnout_service genuinely has no data for this
    # unconfigured state/race, so it returns None (not a fabricated number).
    result = _ballot_preview(db=_EmptyTurnoutSession(), race=_ballot_race())
    assert result["expected_votes_left"] is None


# ---------- _relevance_sort_key / photo-first candidate ordering ----------

def _candidate(id_, name, party="DEM", incumbent=False, withdrawn=False, photo_url=None):
    return Candidate(id=id_, race_id=1, name=name, party=party, incumbent=incumbent, withdrawn=withdrawn, photo_url=photo_url)


def test_relevance_sort_key_photo_beats_better_secondary_value():
    with_photo = _candidate(1, "Has Photo", photo_url="https://example.com/a.jpg")
    without_photo = _candidate(2, "No Photo")
    # Even though `without_photo` gets the "better" (lower/more-relevant)
    # secondary key, a real sourced photo still sorts first.
    assert _relevance_sort_key(with_photo, secondary=1) < _relevance_sort_key(without_photo, secondary=0)


def test_relevance_sort_key_breaks_ties_within_same_photo_group_by_secondary():
    a = _candidate(1, "A", photo_url="https://example.com/a.jpg")
    b = _candidate(2, "B", photo_url="https://example.com/b.jpg")
    assert _relevance_sort_key(a, secondary=0) < _relevance_sort_key(b, secondary=1)


def _ballot_race_multi() -> Race:
    race = Race(id=1, office_id=1, election_type=ElectionType.PRIMARY, party="DEM", election_date=None)
    race.office = Office(state_fips="13", type=OfficeType.GOVERNOR)
    race.candidates = [
        _candidate(1, "Zed NoPhoto Incumbent", incumbent=True),
        _candidate(2, "Amy HasPhoto Challenger", photo_url="https://example.com/amy.jpg"),
        _candidate(3, "Bob HasPhoto Challenger", photo_url="https://example.com/bob.jpg"),
        _candidate(4, "Yara NoPhoto Challenger"),
    ]
    return race


def test_ballot_preview_puts_candidates_with_photos_first_regardless_of_incumbency():
    result = _ballot_preview(db=_EmptyTurnoutSession(), race=_ballot_race_multi())
    names = [c["name"] for c in result["candidates"]]
    # Photo-having candidates (Amy, Bob) both sort ahead of the incumbent
    # (Zed), even though incumbency was the previous sole sort key.
    assert names.index("Amy HasPhoto Challenger") < names.index("Zed NoPhoto Incumbent")
    assert names.index("Bob HasPhoto Challenger") < names.index("Zed NoPhoto Incumbent")


def test_ballot_preview_polled_candidates_beat_unpolled_ones_within_a_photo_group(monkeypatch):
    # Regression case: Alaska's real 16-candidate blanket Senate primary --
    # Dan Sullivan and Mary Peltola are the two actual frontrunners (the
    # only ones with real polling), but a pure incumbent-then-alphabetical
    # sort buried Peltola (non-incumbent) behind several never-polled minor
    # candidates whose names simply came first alphabetically.
    race = Race(id=1, office_id=1, election_type=ElectionType.PRIMARY, party=None, election_date=None)
    race.office = Office(state_fips="02", type=OfficeType.SENATE)
    race.candidates = [
        _candidate(1, "Dan Sullivan", party="REP", incumbent=True, photo_url="https://example.com/sullivan.jpg"),
        _candidate(2, "Amy Alphabetically First", photo_url="https://example.com/amy.jpg"),
        _candidate(3, "Mary Peltola", party="DEM", incumbent=False, photo_url="https://example.com/peltola.jpg"),
    ]
    monkeypatch.setattr(
        "app.api.routes_map.polling_service.average_polling",
        lambda db, r: {"averaged": [
            {"name": "Dan Sullivan", "avg_pct": 0.47},
            {"name": "Mary Peltola", "avg_pct": 0.45},
        ]},
    )
    result = _ballot_preview(db=_EmptyTurnoutSession(), race=race)
    names = [c["name"] for c in result["candidates"]]
    assert names == ["Dan Sullivan", "Mary Peltola", "Amy Alphabetically First"]


def test_ballot_preview_incumbent_then_name_breaks_ties_within_each_photo_group():
    result = _ballot_preview(db=_EmptyTurnoutSession(), race=_ballot_race_multi())
    names = [c["name"] for c in result["candidates"]]
    # Within the "has photo" group: alphabetical (neither is incumbent).
    assert names[:2] == ["Amy HasPhoto Challenger", "Bob HasPhoto Challenger"]
    # Within the "no photo" group: incumbent (Zed) beats non-incumbent (Yara).
    assert names[2:] == ["Zed NoPhoto Incumbent", "Yara NoPhoto Challenger"]


def _snap_for(candidate: Candidate, vote_pct: float | None) -> ResultSnapshot:
    snap = ResultSnapshot(
        race_id=1, county_fips=None, candidate_id=candidate.id, votes=None, vote_pct=vote_pct,
        pct_reporting=0.5, timestamp=datetime.now(timezone.utc), is_final=False,
    )
    snap.candidate = candidate
    return snap


def test_sorted_candidates_higher_vote_share_beats_photo():
    # Live results rank purely by real vote share, most votes first -- a
    # candidate with a real photo but fewer votes must never outrank one
    # with more (unlike _ballot_preview's pre-results photo-first
    # ordering, which has no vote data to rank by at all).
    leader_no_photo = _candidate(1, "Leader NoPhoto")
    runner_up_with_photo = _candidate(2, "RunnerUp HasPhoto", photo_url="https://example.com/x.jpg")
    snaps = [_snap_for(leader_no_photo, 0.60), _snap_for(runner_up_with_photo, 0.40)]
    result = _sorted_candidates(snaps)
    assert [c["name"] for c in result] == ["Leader NoPhoto", "RunnerUp HasPhoto"]


def test_sorted_candidates_ranks_purely_by_vote_pct_descending():
    a = _candidate(1, "A HasPhoto", photo_url="https://example.com/a.jpg")
    b = _candidate(2, "B HasPhoto", photo_url="https://example.com/b.jpg")
    c = _candidate(3, "C NoPhoto")
    d = _candidate(4, "D NoPhoto")
    snaps = [_snap_for(a, 0.10), _snap_for(b, 0.30), _snap_for(c, 0.90), _snap_for(d, 0.50)]
    result = _sorted_candidates(snaps)
    assert [r["name"] for r in result] == ["C NoPhoto", "D NoPhoto", "B HasPhoto", "A HasPhoto"]


def test_sorted_candidates_missing_vote_pct_sorts_last():
    leader = _candidate(1, "Leader")
    no_data = _candidate(2, "NoDataYet")
    snaps = [_snap_for(leader, 0.55), _snap_for(no_data, None)]
    result = _sorted_candidates(snaps)
    assert [c["name"] for c in result] == ["Leader", "NoDataYet"]


class _EmptyTurnoutSession:
    """A fake Session that returns no rows from any query — exercises the
    real (unmocked) turnout_service AND polling_service code paths with
    genuinely absent data, rather than mocking either service itself."""

    def query(self, model):
        return self

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        return None

    def all(self):
        return []


class _StateOnlySession(_EmptyTurnoutSession):
    """Like _EmptyTurnoutSession, but resolves a State query to a real,
    fixed State row — for exercising _round_summary's runoff-state lookup
    without a real DB."""

    def __init__(self, state: State):
        self._state = state

    def first(self):
        return self._state


# ---------- _round_summary: call_state / projected_winner / projected_runoff ----------

def _snap_for_call(candidate: Candidate, votes: int, pct_reporting: float, is_final: bool = False) -> ResultSnapshot:
    s = ResultSnapshot(
        race_id=1, county_fips=None, candidate_id=candidate.id, votes=votes, vote_pct=None,
        pct_reporting=pct_reporting, timestamp=datetime.now(timezone.utc), is_final=is_final,
    )
    s.candidate = candidate
    return s


def _primary_race(state_fips="13", party="DEM", is_runoff=False, office_type=OfficeType.GOVERNOR) -> Race:
    race = Race(id=1, office_id=1, election_type=ElectionType.PRIMARY, party=party, election_date=None, is_runoff=is_runoff)
    race.office = Office(state_fips=state_fips, type=office_type)
    race.call_basis = None
    return race


def test_round_summary_clinched_sets_projected_winner_on_leader_only():
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    snaps = [_snap_for_call(a, 800, 0.9), _snap_for_call(b, 100, 0.9)]
    result = _round_summary(_EmptyTurnoutSession(), _primary_race(), snaps)
    assert result["call_state"] == "clinched"
    by_name = {c["name"]: c for c in result["candidates"]}
    assert by_name["A"]["projected_winner"] is True
    assert by_name["A"]["math_clinched"] is True
    assert by_name["B"]["projected_winner"] is False


def test_source_progress_does_not_label_uncalled_race_mathematically_clinched():
    a=Candidate(id=1,race_id=1,name='A',party='DEM',withdrawn=False)
    b=Candidate(id=2,race_id=1,name='B',party='REP',withdrawn=False)
    snaps=[_snap_for_call(a,800,1.0),_snap_for_call(b,100,1.0)]
    for row in snaps:row.reporting_basis='source_progress'
    result=_round_summary(_EmptyTurnoutSession(),_primary_race(),snaps)
    assert result['call_state']!='clinched'
    assert all(not c['math_clinched'] for c in result['candidates'])


def test_round_summary_too_early_below_min_reporting():
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    snaps = [_snap_for_call(a, 100, 0.1), _snap_for_call(b, 10, 0.1)]
    result = _round_summary(_EmptyTurnoutSession(), _primary_race(), snaps)
    assert result["call_state"] == "too_early"
    assert all(not c["projected_winner"] for c in result["candidates"])


def test_round_summary_no_label_when_results_are_stale_not_live():
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    snaps = [_snap_for_call(a, 55, 0.9), _snap_for_call(b, 45, 0.9)]
    for s in snaps:
        s.timestamp = datetime.now(timezone.utc) - timedelta(days=90)
    assert _round_summary(_EmptyTurnoutSession(), _primary_race(), snaps)["call_state"] is None


def test_round_summary_too_early_with_half_counted_but_too_few_batches():
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    snaps = [_snap_for_call(a, 55, 0.6), _snap_for_call(b, 45, 0.6)]          # one batch only
    assert _round_summary(_EmptyTurnoutSession(), _primary_race(), snaps)["call_state"] == "too_early"
    later = datetime.now(timezone.utc) + timedelta(minutes=1)
    for k in (1, 2):
        for cand, votes in ((a, 55 + k), (b, 45 + k)):
            s = _snap_for_call(cand, votes, 0.6)
            s.timestamp = later + timedelta(minutes=k)
            snaps.append(s)
    assert _round_summary(_EmptyTurnoutSession(), _primary_race(), snaps)["call_state"] == "too_close"        # three batches now


def test_round_summary_too_close_when_margin_not_yet_decisive():
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    snaps = [_snap_for_call(a, 55, 0.9), _snap_for_call(b, 45, 0.9)]
    result = _round_summary(_EmptyTurnoutSession(), _primary_race(), snaps)
    assert result["call_state"] == "too_close"
    assert all(not c["projected_winner"] for c in result["candidates"])


def test_round_summary_projects_runoff_pair_in_a_real_runoff_state():
    # Georgia (GA, fips 13) requires a majority to avoid a runoff. 90%
    # reporting, 95 total votes: outstanding ≈ 10.56.
    #   Outright clinch check: 45 > 35 + 10.56 (45.56)? No -- A hasn't
    #     clinched a majority outright.
    #   Top-two clinch check: 35 > 15 + 10.56 (25.56)? Yes -- B can't be
    #     caught by C, so A and B are both locked into the top two.
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    c = Candidate(id=3, race_id=1, name="C", party="DEM", withdrawn=False)
    snaps = [_snap_for_call(a, 45, 0.9), _snap_for_call(b, 35, 0.9), _snap_for_call(c, 15, 0.9)]
    db = _StateOnlySession(State(fips="13", abbr="GA", name="Georgia"))
    result = _round_summary(db, _primary_race(state_fips="13"), snaps)
    assert result["call_state"] is None            # both runoff spots are projected, so nothing is "too close to call"
    by_name = {c["name"]: c for c in result["candidates"]}
    assert by_name["A"]["projected_runoff"] is True
    assert by_name["B"]["projected_runoff"] is True
    assert by_name["C"]["projected_runoff"] is False
    assert all(not c["projected_winner"] for c in result["candidates"])


def test_round_summary_withholds_projected_winner_when_plurality_clinched_but_not_majority_in_a_runoff_state():
    # Real regression this guards: South Carolina (SC, fips 45) requires a
    # majority to avoid a runoff. 90% reporting, 85 total votes so far,
    # outstanding ~= 9.4: the leader (40) is already unbeatable for 1st
    # place (40 > 25 + 9.4) -- the OLD code showed this as an outright
    # "PROJECTED WINNER" -- but 40 is nowhere close to half of the ~94.4
    # eventual total, so a runoff is still guaranteed. Must show A's own
    # guaranteed top-two spot as projected_runoff instead of a false
    # projected_winner (B's own spot isn't individually locked yet at these
    # numbers -- C could still catch B for the 2nd spot -- same
    # per-candidate reasoning as the blanket-primary case).
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    c = Candidate(id=3, race_id=1, name="C", party="DEM", withdrawn=False)
    snaps = [_snap_for_call(a, 40, 0.9), _snap_for_call(b, 25, 0.9), _snap_for_call(c, 20, 0.9)]
    db = _StateOnlySession(State(fips="45", abbr="SC", name="South Carolina"))
    result = _round_summary(db, _primary_race(state_fips="45"), snaps)
    assert result["call_state"] == "clinched"  # the plain plurality check alone reads "clinched"
    by_name = {c["name"]: c for c in result["candidates"]}
    assert all(not c["projected_winner"] for c in result["candidates"])
    assert by_name["A"]["projected_runoff"] is True
    assert by_name["B"]["projected_runoff"] is False
    assert by_name["C"]["projected_runoff"] is False


def test_round_summary_projects_outright_winner_once_a_real_majority_is_clinched_in_a_runoff_state():
    # Same South Carolina majority-runoff setup, but the leader has now
    # cleared a real guaranteed majority (60 of 100 so far, 90% reporting,
    # outstanding ~= 11.1 -- eventual total <= 111.1, so 60 already exceeds
    # half of that no matter how the rest splits).
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    c = Candidate(id=3, race_id=1, name="C", party="DEM", withdrawn=False)
    snaps = [_snap_for_call(a, 60, 0.9), _snap_for_call(b, 25, 0.9), _snap_for_call(c, 15, 0.9)]
    db = _StateOnlySession(State(fips="45", abbr="SC", name="South Carolina"))
    result = _round_summary(db, _primary_race(state_fips="45"), snaps)
    by_name = {c["name"]: c for c in result["candidates"]}
    assert by_name["A"]["projected_winner"] is True
    assert by_name["A"]["math_clinched"] is True
    assert all(not c["projected_runoff"] for c in result["candidates"])


def test_round_summary_no_runoff_projection_outside_a_runoff_state():
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    c = Candidate(id=3, race_id=1, name="C", party="DEM", withdrawn=False)
    snaps = [_snap_for_call(a, 50, 0.9), _snap_for_call(b, 30, 0.9), _snap_for_call(c, 15, 0.9)]
    # Kentucky (KY) has no primary-runoff system -- never projected here.
    db = _StateOnlySession(State(fips="21", abbr="KY", name="Kentucky"))
    result = _round_summary(db, _primary_race(state_fips="21"), snaps)
    assert all(not c["projected_runoff"] for c in result["candidates"])


# ---------- _round_summary: implied_final_winner_name ----------

def test_round_summary_implies_winner_when_certified_final_with_no_sourced_winner_flag():
    # Real, confirmed gap (2026-08-27): a live provider can mark a race
    # is_final=True (its own count complete/certified) without ever
    # flagging any candidate winner=True -- OklahomaResultsProvider's
    # RaceResultRecord has no winner field at all. Oklahoma's real 2026
    # Governor Democratic primary (Cyndi Munson, 74.9% of a 100%-reporting
    # certified count) showed no WINNER badge at all as a result, even
    # though the certified count already settles it.
    a = Candidate(id=1, race_id=1, name="Munson", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="Johnson", party="DEM", withdrawn=False)
    c = Candidate(id=3, race_id=1, name="Arya", party="DEM", withdrawn=False)
    snaps = [
        _snap_for_call(a, 129225, 1.0, is_final=True),
        _snap_for_call(b, 38414, 1.0, is_final=True),
        _snap_for_call(c, 4824, 1.0, is_final=True),
    ]
    # Kentucky (no primary-runoff system) -- a plain plurality is already a
    # win here, no majority requirement in play.
    db = _StateOnlySession(State(fips="21", abbr="KY", name="Kentucky"))
    result = _round_summary(db, _primary_race(state_fips="21"), snaps)
    by_name = {cd["name"]: cd for cd in result["candidates"]}
    assert by_name["Munson"]["winner"] is True
    # Never explicitly flagged for these two -- None (unflagged), not a
    # literal False, same as a real sourced "not the winner" ends up here.
    assert not by_name["Johnson"]["winner"]
    assert not by_name["Arya"]["winner"]


def test_round_summary_never_implies_winner_over_a_real_sourced_result():
    # A real sourced winner=True must never be second-guessed by the
    # implied-winner fallback, even if it disagrees with plain vote share
    # (e.g. a since-corrected count).
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    snap_a = _snap_for_call(a, 100, 1.0, is_final=True)
    snap_a.winner = False
    snap_b = _snap_for_call(b, 40, 1.0, is_final=True)
    snap_b.winner = True
    db = _StateOnlySession(State(fips="21", abbr="KY", name="Kentucky"))
    result = _round_summary(db, _primary_race(state_fips="21"), [snap_a, snap_b])
    by_name = {cd["name"]: cd for cd in result["candidates"]}
    assert by_name["A"]["winner"] is False
    assert by_name["B"]["winner"] is True


def test_round_summary_withholds_implied_winner_in_a_majority_runoff_state_without_a_real_majority():
    # A majority-runoff state's first-round primary is genuinely undecided
    # (a real runoff is still needed) once nobody has an outright majority,
    # even once the source's own count is certified/final -- a certified
    # 45% plurality must never imply a "winner" there.
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    c = Candidate(id=3, race_id=1, name="C", party="DEM", withdrawn=False)
    snaps = [
        _snap_for_call(a, 45, 1.0, is_final=True),
        _snap_for_call(b, 35, 1.0, is_final=True),
        _snap_for_call(c, 20, 1.0, is_final=True),
    ]
    db = _StateOnlySession(State(fips="45", abbr="SC", name="South Carolina"))
    result = _round_summary(db, _primary_race(state_fips="45"), snaps)
    assert all(not cd["winner"] for cd in result["candidates"])


def test_round_summary_implies_winner_in_a_majority_runoff_state_with_a_real_majority():
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    snaps = [
        _snap_for_call(a, 60, 1.0, is_final=True),
        _snap_for_call(b, 40, 1.0, is_final=True),
    ]
    db = _StateOnlySession(State(fips="45", abbr="SC", name="South Carolina"))
    result = _round_summary(db, _primary_race(state_fips="45"), snaps)
    by_name = {cd["name"]: cd for cd in result["candidates"]}
    assert by_name["A"]["winner"] is True
    assert not by_name["B"]["winner"]


def test_round_summary_no_runoff_projection_when_real_runoff_already_known():
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    c = Candidate(id=3, race_id=1, name="C", party="DEM", withdrawn=False)
    snaps = [_snap_for_call(a, 45, 0.9), _snap_for_call(b, 35, 0.9), _snap_for_call(c, 15, 0.9)]
    db = _StateOnlySession(State(fips="13", abbr="GA", name="Georgia"))
    # advanced_names already real/sourced (a real runoff Race row exists) --
    # this app's own live math projection must defer to it, not compute a
    # second, possibly-redundant opinion.
    result = _round_summary(db, _primary_race(state_fips="13"), snaps, advanced_names={"A", "B"})
    assert all(not c["projected_runoff"] for c in result["candidates"])
    by_name = {c["name"]: c for c in result["candidates"]}
    assert by_name["A"]["advanced"] is True
    assert by_name["B"]["advanced"] is True
    assert not by_name["C"]["advanced"]


def test_round_summary_no_projected_winner_when_plurality_clinched_but_real_runoff_already_known():
    # Real regression this guards (2026-08-22): South Carolina's real Aug
    # 11 2026 US Senate special Republican primary. Darline Graham was
    # unbeatable for 1st place (call_state == "clinched", plain plurality)
    # with only ~33% of the real vote -- nowhere near SC's real 50%
    # majority requirement -- and a real runoff Race already existed
    # (advanced_names known, sourced). The branch that handles "ordinary
    # primary, majority-runoff state" correctly declines to project
    # anything once advanced_names is known (see the test above) -- but
    # the OLD code's final catch-all branch (meant only for a runoff race
    # itself, or a GENERAL race) had no matching guard, and unconditionally
    # showed Graham as a plain "WINNER" (projected_winner + math_clinched)
    # months before her own real runoff even happens. Same numbers as
    # test_round_summary_withholds_projected_winner_when_plurality_
    # clinched_but_not_majority_in_a_runoff_state (call_state == "clinched"
    # there), but with advanced_names now known too.
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    c = Candidate(id=3, race_id=1, name="C", party="DEM", withdrawn=False)
    snaps = [_snap_for_call(a, 40, 0.9), _snap_for_call(b, 25, 0.9), _snap_for_call(c, 20, 0.9)]
    db = _StateOnlySession(State(fips="45", abbr="SC", name="South Carolina"))
    result = _round_summary(db, _primary_race(state_fips="45"), snaps, advanced_names={"A", "B"})
    assert result["call_state"] == "clinched"  # the plain plurality check alone still reads "clinched"
    assert all(not c["projected_winner"] for c in result["candidates"])
    assert all(not c["math_clinched"] for c in result["candidates"])
    assert all(not c["projected_runoff"] for c in result["candidates"])
    by_name = {c["name"]: c for c in result["candidates"]}
    assert by_name["A"]["advanced"] is True
    assert by_name["B"]["advanced"] is True
    assert by_name["A"]["winner"] is False  # the source's own raw winner flag is overridden too


def test_round_summary_no_blanket_projection_for_a_state_with_no_advance_count_configured():
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="REP", withdrawn=False)
    c = Candidate(id=3, race_id=1, name="C", party="DEM", withdrawn=False)
    snaps = [_snap_for_call(a, 50, 0.9), _snap_for_call(b, 30, 0.9), _snap_for_call(c, 15, 0.9)]
    # party=None marks a blanket/jungle primary, but Georgia isn't a real
    # blanket-primary state at all (this is just exercising the "no
    # advance-count fact for this state" gap) -- see
    # test_round_summary_projects_top_four_advance_in_alaska_blanket_primary
    # for a real blanket-primary state that DOES get a projection.
    db = _StateOnlySession(State(fips="13", abbr="GA", name="Georgia"))
    result = _round_summary(db, _primary_race(state_fips="13", party=None), snaps)
    assert all(not c["projected_runoff"] for c in result["candidates"])


def test_round_summary_projects_top_four_advance_in_alaska_blanket_primary():
    # Alaska's real top-four nonpartisan blanket primary (see
    # blanket_primary_states.py) -- 90% reporting, 245 total votes:
    # outstanding ≈ 27.2. #4 has 40, #5 has 10 -- 40 > 10 + 27.2, so #5 can't
    # catch #4: the top four are mathematically locked in.
    names = ["A", "B", "C", "D", "E"]
    candidates = [Candidate(id=i + 1, race_id=1, name=n, party=None, withdrawn=False) for i, n in enumerate(names)]
    votes = [80, 60, 55, 40, 10]
    snaps = [_snap_for_call(c, v, 0.9) for c, v in zip(candidates, votes)]
    db = _StateOnlySession(State(fips="02", abbr="AK", name="Alaska"))
    result = _round_summary(db, _primary_race(state_fips="02", party=None), snaps)
    by_name = {c["name"]: c for c in result["candidates"]}
    assert by_name["A"]["projected_runoff"] is True
    assert by_name["B"]["projected_runoff"] is True
    assert by_name["C"]["projected_runoff"] is True
    assert by_name["D"]["projected_runoff"] is True
    assert by_name["E"]["projected_runoff"] is False
    assert all(not c["projected_winner"] for c in result["candidates"])
    # projected_runoff is always pure real-vote arithmetic (never a
    # statistical prediction) -- the frontend shows "ADVANCES TO GENERAL"
    # outright for a blanket primary's advancer, so math_clinched must be
    # True here.
    assert by_name["A"]["math_clinched"] is True
    # The entire top-four group is simultaneously locked here -- the
    # frontend badge (map_app.js candidateBadges) uses this, not the
    # per-candidate projected_runoff flag alone, to decide between the
    # unhedged "ADVANCES TO GENERAL" and the hedged "PROJECTED TO ADVANCE".
    assert result["blanket_top_n_locked"] is True


def test_round_summary_final_blanket_primary_advances_top_n_with_no_safety_margin():
    # Real, confirmed gap this closes (2026-09-02): Alaska's real 2026
    # Senate primary reached is_final=True/100% reporting with a real
    # 109-vote margin at the 4th/5th cutoff in a ~166,000-vote race --
    # far too small to clear clinched_advancers_from_snapshots's own
    # UNCOUNTED_BALLOT_SAFETY_MARGIN floor (0.5% of total votes, built for
    # a still-counting race), so nobody showed as "advanced" at all even
    # though the real, certified count already settled it outright. A
    # final/certified result needs zero safety margin -- just the real
    # top-N by certified vote count.
    names = ["A", "B", "C", "D", "E"]
    candidates = [Candidate(id=i + 1, race_id=1, name=n, party=None, withdrawn=False) for i, n in enumerate(names)]
    votes = [82244, 68726, 4107, 1850, 1741]  # real AK Senate primary counts; D beats E by just 109
    snaps = [_snap_for_call(c, v, 1.0, is_final=True) for c, v in zip(candidates, votes)]
    db = _StateOnlySession(State(fips="02", abbr="AK", name="Alaska"))
    result = _round_summary(db, _primary_race(state_fips="02", party=None), snaps)
    by_name = {c["name"]: c for c in result["candidates"]}
    assert by_name["A"]["advanced"] is True
    assert by_name["B"]["advanced"] is True
    assert by_name["C"]["advanced"] is True
    assert by_name["D"]["advanced"] is True
    assert by_name["E"]["advanced"] is None
    # A final result is a real, sourced fact, never a hedged projection --
    # the frontend must show plain "ADVANCED" language, not "PROJECTED".
    assert all(not c["projected_runoff"] for c in result["candidates"])
    assert result["blanket_top_n_locked"] is True


def test_round_summary_final_blanket_primary_includes_a_genuine_tie_at_the_cutoff():
    # A real exact tie for the last advancing spot must never be
    # arbitrarily broken by list/insertion order -- both tied candidates
    # are real, certain advancers.
    names = ["A", "B", "C", "D", "E"]
    candidates = [Candidate(id=i + 1, race_id=1, name=n, party=None, withdrawn=False) for i, n in enumerate(names)]
    votes = [800, 600, 500, 300, 300]  # D and E genuinely tied for the 4th spot
    snaps = [_snap_for_call(c, v, 1.0, is_final=True) for c, v in zip(candidates, votes)]
    db = _StateOnlySession(State(fips="02", abbr="AK", name="Alaska"))
    result = _round_summary(db, _primary_race(state_fips="02", party=None), snaps)
    by_name = {c["name"]: c for c in result["candidates"]}
    assert by_name["D"]["advanced"] is True
    assert by_name["E"]["advanced"] is True


def test_round_summary_alaska_locks_in_a_dominant_leader_while_fourth_place_is_still_contested():
    # Real scenario this app got wrong before per-candidate clinching (see
    # top_n_clinched_indices): NBC called Peltola/Sullivan individually in
    # the real 2026 Alaska Senate primary well before the fight for the
    # other two top-four spots was settled. Here, #4 (40) vs #5 (35) is
    # still open (90% reporting, 270 total: outstanding=30; 40 is NOT > 35
    # + 30), but #1 (80) individually clears that same bar (80 > 65) and
    # must be shown as advancing regardless.
    names = ["A", "B", "C", "D", "E"]
    candidates = [Candidate(id=i + 1, race_id=1, name=n, party=None, withdrawn=False) for i, n in enumerate(names)]
    votes = [80, 60, 55, 40, 35]
    snaps = [_snap_for_call(c, v, 0.9) for c, v in zip(candidates, votes)]
    db = _StateOnlySession(State(fips="02", abbr="AK", name="Alaska"))
    result = _round_summary(db, _primary_race(state_fips="02", party=None), snaps)
    by_name = {c["name"]: c for c in result["candidates"]}
    assert by_name["A"]["projected_runoff"] is True
    assert by_name["B"]["projected_runoff"] is False
    assert by_name["C"]["projected_runoff"] is False
    assert by_name["D"]["projected_runoff"] is False
    assert by_name["E"]["projected_runoff"] is False
    # Only A's own spot is individually locked -- the group as a whole
    # (who takes the 4th spot) is still genuinely contested, so the
    # frontend must say "PROJECTED TO ADVANCE" for A, not the unhedged
    # "ADVANCES TO GENERAL" (see candidateBadges's blanketTopNLocked check).
    assert result["blanket_top_n_locked"] is False


def test_round_summary_projects_top_two_advance_in_california_blanket_primary():
    # California's real top-two nonpartisan blanket primary. 90% reporting,
    # 95 total votes: outstanding ≈ 10.56. Outright clinch check: 45 > 35 +
    # 10.56 (45.56)? No. Top-two clinch check: 35 > 15 + 10.56 (25.56)? Yes.
    a = Candidate(id=1, race_id=1, name="A", party=None, withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party=None, withdrawn=False)
    c = Candidate(id=3, race_id=1, name="C", party=None, withdrawn=False)
    snaps = [_snap_for_call(a, 45, 0.9), _snap_for_call(b, 35, 0.9), _snap_for_call(c, 15, 0.9)]
    db = _StateOnlySession(State(fips="06", abbr="CA", name="California"))
    result = _round_summary(db, _primary_race(state_fips="06", party=None), snaps)
    by_name = {c["name"]: c for c in result["candidates"]}
    assert by_name["A"]["projected_runoff"] is True
    assert by_name["B"]["projected_runoff"] is True
    assert by_name["C"]["projected_runoff"] is False
    assert result["blanket_top_n_locked"] is True  # the whole top-two group is locked here


def test_round_summary_alaska_never_shows_a_single_projected_winner_even_with_a_dominant_leader():
    # A's massive lead over B would read as an outright "clinched" call
    # state on its own (an ordinary partisan race's single-winner concept)
    # -- but a blanket primary never has a single winner, so this must
    # still evaluate (and, here, satisfy) the real top-four/fifth-place
    # check instead of showing a misleading single "projected winner".
    names = ["A", "B", "C", "D", "E"]
    candidates = [Candidate(id=i + 1, race_id=1, name=n, party=None, withdrawn=False) for i, n in enumerate(names)]
    # 95% reporting, 665 total votes: outstanding ≈ 35.0. Outright #1-vs-#2
    # clinch: 500 > 60 + 35 -- trivially true. Top-four/fifth-place clinch:
    # 45 > 5 + 35 (40) -- also true, with real margin to spare.
    votes = [500, 60, 55, 45, 5]
    snaps = [_snap_for_call(c, v, 0.95) for c, v in zip(candidates, votes)]
    db = _StateOnlySession(State(fips="02", abbr="AK", name="Alaska"))
    result = _round_summary(db, _primary_race(state_fips="02", party=None), snaps)
    assert result["call_state"] == "clinched"  # the raw #1-vs-#2 arithmetic signal, unrelated to blanket handling
    assert all(not c["projected_winner"] for c in result["candidates"])
    by_name = {c["name"]: c for c in result["candidates"]}
    assert by_name["A"]["projected_runoff"] is True
    assert by_name["D"]["projected_runoff"] is True
    assert by_name["E"]["projected_runoff"] is False
    # B and C (60, 55) also individually clear the same 40-vote bound as D
    # -- the whole top-four group is simultaneously locked here too.
    assert result["blanket_top_n_locked"] is True


def test_round_summary_no_blanket_projection_when_real_advance_already_known():
    names = ["A", "B", "C", "D", "E"]
    candidates = [Candidate(id=i + 1, race_id=1, name=n, party=None, withdrawn=False) for i, n in enumerate(names)]
    votes = [80, 60, 55, 40, 10]
    snaps = [_snap_for_call(c, v, 0.9) for c, v in zip(candidates, votes)]
    db = _StateOnlySession(State(fips="02", abbr="AK", name="Alaska"))
    # A real advanced_names set (a real sourced "advanced" flag) already
    # answers this -- this app's own live math projection must defer to it.
    result = _round_summary(
        db, _primary_race(state_fips="02", party=None), snaps, advanced_names={"A", "B", "C", "D"}
    )
    assert all(not c["projected_runoff"] for c in result["candidates"])
    by_name = {c["name"]: c for c in result["candidates"]}
    assert by_name["A"]["advanced"] is True
    assert by_name["E"]["advanced"] is not True


def test_round_summary_call_state_none_when_final():
    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    snaps = [_snap_for_call(a, 800, 1.0, is_final=True), _snap_for_call(b, 100, 1.0, is_final=True)]
    result = _round_summary(_EmptyTurnoutSession(), _primary_race(), snaps)
    assert result["call_state"] is None
    assert all(not c["projected_winner"] for c in result["candidates"])


# ---------- _round_summary: AP-style general-election projection
# (ap_style_call_service.py) ----------

class _MultiModelSession:
    """Returns different canned rows depending on which model .query() is
    called with -- same pattern as test_results_provider.py's
    _ModelAwareSession, needed since the AP-style branch queries
    ResultSnapshot (per-county), HistoricalCountyResult, and State all
    through the same db object."""

    def __init__(self, rows_by_model, state=None):
        self._rows_by_model = rows_by_model
        self._state = state
        self._current = None

    def query(self, model):
        self._current = model
        return self

    def execute(self, statement, params=None):
        """The indexed current-row selection (app/services/snapshot_selection.py): the canned county rows."""
        from types import SimpleNamespace
        rows = self._rows_by_model.get(ResultSnapshot, [])
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return self._rows_by_model.get(self._current, [])

    def first(self):
        if self._current is State:
            return self._state
        rows = self._rows_by_model.get(self._current, [])
        return rows[0] if rows else None

    def close(self):
        pass


def _general_race(state_fips="12") -> Race:
    race = Race(id=1, office_id=1, election_type=ElectionType.GENERAL, party=None, election_date=None, is_runoff=False)
    race.office = Office(state_fips=state_fips, type=OfficeType.SENATE)
    race.call_basis = None
    race.candidates = [
        Candidate(id=1, race_id=1, name="Rep Candidate", party="REP", withdrawn=False),
        Candidate(id=2, race_id=1, name="Dem Candidate", party="DEM", withdrawn=False),
    ]
    return race


def _county_snap(race, candidate, county_fips, votes, pct_reporting):
    s = ResultSnapshot(
        race_id=race.id, county_fips=county_fips, candidate_id=candidate.id, votes=votes, vote_pct=None,
        pct_reporting=pct_reporting, timestamp=datetime.now(timezone.utc), is_final=False,
    )
    s.candidate = candidate
    return s


def _historical_row(county_fips, rep_votes, dem_votes):
    return HistoricalCountyResult(
        id=hash(county_fips) % 100000, state_fips="12", county_fips=county_fips, source_county_fips=county_fips,
        office_type=HistoricalOfficeType.PRESIDENT, year=2024, race_label="",
        rep_votes=rep_votes, dem_votes=dem_votes, other_votes=0, source_url="https://example.com",
    )


def test_round_summary_ap_style_model_calls_earlier_than_the_old_arithmetic(monkeypatch):
    # Real-shaped scenario: statewide totals (590 R / 510 D @ 60% reporting)
    # are too close for the old pure-arithmetic check alone (verified:
    # is_mathematically_clinched([590, 510], 0.6) is False). But this
    # app's own real per-county data plus real historical county lean
    # together support a confident projection (verified via
    # ap_style_call_service directly: rep_projected=930, dem_projected=570,
    # uncovered_remaining_votes=0 -- Rep clinches).
    race = _general_race()
    rep, dem = race.candidates
    county_snaps = [
        _county_snap(race, rep, "12001", 550, 1.0),
        _county_snap(race, dem, "12001", 450, 1.0),
        _county_snap(race, rep, "12003", 40, 0.20),
        _county_snap(race, dem, "12003", 60, 0.20),
    ]
    historical = [_historical_row("12001", 500, 500), _historical_row("12003", 800, 200)]
    db = _MultiModelSession(
        {ResultSnapshot: county_snaps, HistoricalCountyResult: historical},
        state=State(fips="12", abbr="FL", name="Florida"),
    )
    monkeypatch.setattr(nbc_call_service, "fetch_corroboration_votes_for_race", lambda db, race: None)

    statewide_snaps = [_snap_for_call(rep, 590, 0.6), _snap_for_call(dem, 510, 0.6)]
    result = _round_summary(db, race, statewide_snaps)

    assert result["call_state"] != "clinched"  # the old arithmetic alone would not have called this
    assert result["call_state"] is None        # ... and the projection did, so no "Too Close to Call" banner sits beside the PROJECTED WINNER row
    by_name = {c["name"]: c for c in result["candidates"]}
    assert by_name["Rep Candidate"]["projected_winner"] is True
    assert by_name["Dem Candidate"]["projected_winner"] is False
    # A real statistical county-lean projection, not a pure-arithmetic
    # certainty -- must keep saying "PROJECTED WINNER" on the frontend, so
    # math_clinched must be False here even though projected_winner is True.
    assert by_name["Rep Candidate"]["math_clinched"] is False


def test_round_summary_ap_style_model_falls_back_without_real_per_county_data():
    # No ResultSnapshot rows with county_fips set at all -- a real,
    # disclosed gap (most states/races today) -- must fall back to the
    # plain arithmetic check unchanged, not silently do nothing.
    race = _general_race()
    rep, dem = race.candidates
    db = _MultiModelSession({}, state=State(fips="12", abbr="FL", name="Florida"))
    statewide_snaps = [_snap_for_call(rep, 800, 0.9), _snap_for_call(dem, 100, 0.9)]
    result = _round_summary(db, race, statewide_snaps)
    assert result["call_state"] == "clinched"
    by_name = {c["name"]: c for c in result["candidates"]}
    assert by_name["Rep Candidate"]["projected_winner"] is True
    # The plain arithmetic fallback (no ap_style data available) IS a pure
    # real-vote certainty -- math_clinched must be True here, unlike the
    # ap_style-sourced case above.
    assert by_name["Rep Candidate"]["math_clinched"] is True


def test_round_summary_ap_style_model_withheld_when_external_votes_disagree(monkeypatch):
    # Same real per-county/historical setup that clinches above, but an
    # independent real vote-count source (NBC) reports a two-party split
    # that flatly disagrees -- the projection must be withheld entirely
    # (never partially trusted) rather than override a real data-quality
    # red flag.
    race = _general_race()
    rep, dem = race.candidates
    county_snaps = [
        _county_snap(race, rep, "12001", 550, 1.0),
        _county_snap(race, dem, "12001", 450, 1.0),
        _county_snap(race, rep, "12003", 40, 0.20),
        _county_snap(race, dem, "12003", 60, 0.20),
    ]
    historical = [_historical_row("12001", 500, 500), _historical_row("12003", 800, 200)]
    db = _MultiModelSession(
        {ResultSnapshot: county_snaps, HistoricalCountyResult: historical},
        state=State(fips="12", abbr="FL", name="Florida"),
    )
    # NBC's real vote counts show the DEM candidate comfortably ahead --
    # the opposite of this app's own projected leader.
    monkeypatch.setattr(
        nbc_call_service, "fetch_corroboration_votes_for_race", lambda db, race: {1: 300, 2: 700}
    )

    statewide_snaps = [_snap_for_call(rep, 590, 0.6), _snap_for_call(dem, 510, 0.6)]
    result = _round_summary(db, race, statewide_snaps)
    assert all(not c["projected_winner"] for c in result["candidates"])


# ---------- _synthesize_statewide_from_snapshots ----------
#
# Real gap this guards (2026-09-02): Massachusetts's own real per-town
# architecture has no unified statewide feed at all (see
# massachusetts_client.py's module docstring) -- MassachusettsResultsProvider
# only ever writes per-town (county_fips set) ResultSnapshot rows, never a
# separate statewide (county_fips IS NULL) total. race_results only ever
# looked for that statewide row, so real, correctly-fetched per-town votes
# (confirmed flowing into the DB) never reached the UI -- the candidate
# list kept showing "no votes yet" underneath genuinely reported results.

def _ma_town_snap(race, candidate, town_fips, votes, timestamp):
    s = ResultSnapshot(
        race_id=race.id, county_fips=town_fips, candidate_id=candidate.id, votes=votes, vote_pct=None,
        pct_reporting=1.0, timestamp=timestamp, is_final=False,
    )
    s.candidate = candidate
    return s


def _ma_senate_race() -> Race:
    race = Race(id=44, office_id=1, election_type=ElectionType.PRIMARY, party="DEM", election_date=None)
    race.office = Office(state_fips="25", type=OfficeType.SENATE)
    race.candidates = [
        Candidate(id=1, race_id=44, name="Ed Markey", party="DEM", withdrawn=False),
        Candidate(id=2, race_id=44, name="Seth Moulton", party="DEM", withdrawn=False),
    ]
    return race


def test_synthesize_statewide_sums_votes_across_towns():
    race = _ma_senate_race()
    markey, moulton = race.candidates
    now = datetime.now(timezone.utc)
    snaps = [
        _ma_town_snap(race, markey, "2502333220", 1036, now),   # Kingston
        _ma_town_snap(race, moulton, "2502333220", 513, now),
        _ma_town_snap(race, markey, "2501705805", 2994, now),   # Billerica
        _ma_town_snap(race, moulton, "2501705805", 1848, now),
    ]
    registration = {"2502333220": 11689, "2501705805": 31927, "2500123105": 28893}  # third town not reporting

    synthesized = _synthesize_statewide_from_snapshots(race, snaps, registration)

    by_name = {s.candidate.name: s for s in synthesized}
    assert by_name["Ed Markey"].votes == 1036 + 2994
    assert by_name["Seth Moulton"].votes == 513 + 1848


def test_synthesize_statewide_computes_real_vote_pct_from_matched_total():
    race = _ma_senate_race()
    markey, moulton = race.candidates
    now = datetime.now(timezone.utc)
    snaps = [
        _ma_town_snap(race, markey, "2502333220", 750, now),
        _ma_town_snap(race, moulton, "2502333220", 250, now),
    ]
    synthesized = _synthesize_statewide_from_snapshots(race, snaps, {"2502333220": 11689})
    by_name = {s.candidate.name: s for s in synthesized}
    assert by_name["Ed Markey"].vote_pct == pytest.approx(0.75)
    assert by_name["Seth Moulton"].vote_pct == pytest.approx(0.25)


def test_synthesize_statewide_pct_reporting_reflects_real_registered_voter_coverage():
    # Only Kingston (11,689 registered) is reporting out of a real 3-town
    # state total of 11,689 + 31,927 + 28,893 -- never a guessed fraction.
    race = _ma_senate_race()
    markey, moulton = race.candidates
    now = datetime.now(timezone.utc)
    snaps = [_ma_town_snap(race, markey, "2502333220", 750, now), _ma_town_snap(race, moulton, "2502333220", 250, now)]
    registration = {"2502333220": 11689, "2501705805": 31927, "2500123105": 28893}

    synthesized = _synthesize_statewide_from_snapshots(race, snaps, registration)

    expected = 11689 / (11689 + 31927 + 28893)
    assert all(s.pct_reporting == pytest.approx(expected) for s in synthesized)


def test_synthesize_statewide_uses_latest_snapshot_per_town_candidate_not_both():
    # A town re-polled later in the night must not have its earlier, stale
    # snapshot ALSO summed in alongside the fresh one -- only the latest
    # per (town, candidate) counts.
    race = _ma_senate_race()
    markey, moulton = race.candidates
    stale = datetime.now(timezone.utc)
    fresh = stale + timedelta(minutes=20)
    snaps = [
        _ma_town_snap(race, markey, "2502333220", 300, stale),
        _ma_town_snap(race, markey, "2502333220", 1036, fresh),
        _ma_town_snap(race, moulton, "2502333220", 513, fresh),
    ]
    synthesized = _synthesize_statewide_from_snapshots(race, snaps, {"2502333220": 11689})
    by_name = {s.candidate.name: s for s in synthesized}
    assert by_name["Ed Markey"].votes == 1036


def test_synthesize_statewide_empty_snapshots_returns_empty():
    race = _ma_senate_race()
    assert _synthesize_statewide_from_snapshots(race, [], {}) == []


def test_synthesize_statewide_synthesized_snapshot_never_marked_final():
    # A partial, synthesized sum across a real disclosed subset of towns
    # is never the source's own certified/final count.
    race = _ma_senate_race()
    markey, moulton = race.candidates
    now = datetime.now(timezone.utc)
    snaps = [_ma_town_snap(race, markey, "2502333220", 750, now), _ma_town_snap(race, moulton, "2502333220", 250, now)]
    synthesized = _synthesize_statewide_from_snapshots(race, snaps, {"2502333220": 11689})
    assert all(not s.is_final for s in synthesized)


def _batches(candidates_votes, pct, n):
    snaps = []
    base = datetime.now(timezone.utc)
    for k in range(n):
        for cand, votes in candidates_votes:
            s = _snap_for_call(cand, votes + k, pct)
            s.timestamp = base + timedelta(minutes=k)
            snaps.append(s)
    return snaps


def test_round_summary_plenty_of_vote_with_no_reporting_figure_is_too_close_not_too_early(monkeypatch):
    import app.api.routes_map as rm

    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    monkeypatch.setattr(rm, "_expected_votes_left", lambda db, race: 400_000)        # a sourced historical-turnout baseline
    snaps = _batches([(a, 330_000), (b, 320_000)], 0.0, 4)                           # the source reports 0% reporting yet ~650k votes are counted
    assert _round_summary(_EmptyTurnoutSession(), _primary_race(), snaps)["call_state"] == "too_close"


def test_round_summary_no_reporting_figure_and_no_baseline_stays_too_early(monkeypatch):
    import app.api.routes_map as rm

    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    monkeypatch.setattr(rm, "_expected_votes_left", lambda db, race: None)
    snaps = _batches([(a, 330_000), (b, 320_000)], 0.0, 4)
    assert _round_summary(_EmptyTurnoutSession(), _primary_race(), snaps)["call_state"] == "too_early"       # never a guessed share


def test_round_summary_small_count_against_a_large_baseline_is_still_too_early(monkeypatch):
    import app.api.routes_map as rm

    a = Candidate(id=1, race_id=1, name="A", party="DEM", withdrawn=False)
    b = Candidate(id=2, race_id=1, name="B", party="DEM", withdrawn=False)
    monkeypatch.setattr(rm, "_expected_votes_left", lambda db, race: 1_000_000)
    snaps = _batches([(a, 6_000), (b, 5_000)], 0.0, 4)
    assert _round_summary(_EmptyTurnoutSession(), _primary_race(), snaps)["call_state"] == "too_early"
