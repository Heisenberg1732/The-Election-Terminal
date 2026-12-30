from datetime import date, datetime, time, timezone
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.election import (
    Candidate, ElectionType, Office, OfficeType, PollClose, Race, RaceStatus, ResultSnapshot, State,
)
from app.services import race_calling_service
from app.services.race_calling_service import (
    UNCOUNTED_BALLOT_SAFETY_MARGIN,
    best_snapshot_per_candidate,
    call_state,
    clinched_advancers_from_snapshots,
    clinched_from_records,
    clinched_leader_from_snapshots,
    estimated_outstanding_votes,
    is_majority_clinched,
    is_mathematically_clinched,
    is_statewide_final,
    is_top_n_clinched,
    is_top_n_clinched_from_snapshots,
    is_top_two_clinched,
    reconcile_status_from_sourced_results,
    top_n_clinched_indices,
)


def _record(candidate_external_id, votes, county_fips=None, pct_reporting=0.9):
    return SimpleNamespace(
        candidate_external_id=candidate_external_id,
        votes=votes,
        county_fips=county_fips,
        pct_reporting=pct_reporting,
    )


# ---------- is_mathematically_clinched ----------

def test_not_clinched_below_min_reporting_threshold():
    # Leader up 1000-to-1 -- an overwhelming margin, but reporting is still
    # below the safety threshold, so this must not call yet.
    assert not is_mathematically_clinched([100_000, 100], pct_reporting=0.10)


def test_clinched_when_leader_exceeds_second_plus_outstanding():
    # 90% reporting, 100 total votes so far: outstanding = 100*0.1/0.9 ≈ 11.1
    # (safety-margin floor of 100*0.005=0.5 doesn't bind here). Leader 80,
    # second 20 -- 80 > 20 + 11.1, so a comeback is mathematically impossible.
    assert is_mathematically_clinched([80, 20], pct_reporting=0.9)


def test_not_clinched_when_second_could_still_catch_up():
    # Same 90% reporting, but a close race: 55 vs 45 -- outstanding ≈ 11.1,
    # 55 is NOT > 45 + 11.1 (56.1), so still mathematically possible.
    assert not is_mathematically_clinched([55, 45], pct_reporting=0.9)


def test_all_precincts_reporting_still_applies_safety_margin_floor():
    # 100% precincts reporting but no certification (this function is only
    # ever consulted when a provider hasn't certified — see module
    # docstring) -- outstanding is floored at 0.5% of total votes, not 0,
    # so a wafer-thin uncertified margin never auto-calls.
    total = 100_000
    margin = round(total * UNCOUNTED_BALLOT_SAFETY_MARGIN) - 1
    leader = total // 2 + margin // 2 + 1
    second = total - leader
    assert not is_mathematically_clinched([leader, second], pct_reporting=1.0)


def test_all_precincts_reporting_clinches_once_margin_clears_the_floor():
    leader = 90_000
    second = 10_000  # 80,000 margin, way past the 500-vote floor
    assert is_mathematically_clinched([leader, second], pct_reporting=1.0)


def test_no_pct_reporting_never_clinches():
    assert not is_mathematically_clinched([1000, 1], pct_reporting=None)


def test_single_candidate_never_clinches():
    # Nothing to compare against -- not this function's job to call an
    # uncontested race (that's handled elsewhere as "uncontested", not CALLED).
    assert not is_mathematically_clinched([1000], pct_reporting=0.9)


def test_zero_total_votes_never_clinches():
    assert not is_mathematically_clinched([0, 0], pct_reporting=0.9)


def test_estimated_outstanding_votes_floors_at_safety_margin():
    # At 99.9% reporting the raw extrapolation is tiny -- the floor takes over.
    total = 1_000_000
    raw = total * (1 - 0.999) / 0.999
    floor = total * UNCOUNTED_BALLOT_SAFETY_MARGIN
    assert raw < floor
    assert estimated_outstanding_votes(total, 0.999) == floor


# ---------- is_top_two_clinched ----------

def test_top_two_clinched_when_third_place_cannot_catch_second():
    # 90% reporting, 100 total votes: outstanding ≈ 11.1. #2 has 30, #3 has
    # 15 -- 30 > 15 + 11.1, so #3 can't catch #2 even winning everything left.
    assert is_top_two_clinched([50, 30, 15, 5], pct_reporting=0.9)


def test_top_two_not_clinched_when_third_could_still_catch_second():
    # #2 has 30, #3 has 25 -- 30 is NOT > 25 + 11.1 (36.1), still possible.
    assert not is_top_two_clinched([50, 30, 25, 5], pct_reporting=0.9)


def test_top_two_clinched_false_below_min_reporting():
    assert not is_top_two_clinched([50, 30, 15], pct_reporting=0.10)


def test_top_two_clinched_false_with_only_two_candidates():
    # No third-place threat exists at all -- not a runoff scenario.
    assert not is_top_two_clinched([60, 40], pct_reporting=0.9)


def test_top_two_clinched_false_zero_votes():
    assert not is_top_two_clinched([0, 0, 0], pct_reporting=0.9)


# ---------- is_top_n_clinched (generalizes is_top_two_clinched -- e.g.
# n=4 for Alaska's real top-four blanket primary) ----------

def test_top_n_clinched_when_fifth_place_cannot_catch_fourth():
    # 90% reporting, 220 total votes: outstanding ≈ 24.4. #4 has 40, #5 has
    # 10 -- 40 > 10 + 24.4, so #5 can't catch #4 even winning everything left.
    votes = [80, 60, 50, 40, 10]
    assert is_top_n_clinched(votes, pct_reporting=0.9, n=4)


def test_top_n_not_clinched_when_fifth_place_could_still_catch_fourth():
    # #4 has 40, #5 has 30 -- 40 is NOT > 30 + 24.4 (54.4), still possible.
    votes = [80, 60, 50, 40, 30]
    assert not is_top_n_clinched(votes, pct_reporting=0.9, n=4)


def test_top_n_clinched_false_below_min_reporting():
    assert not is_top_n_clinched([80, 60, 50, 40, 10], pct_reporting=0.10, n=4)


def test_top_n_clinched_false_with_exactly_n_candidates():
    # No (n+1)th-place threat exists at all.
    assert not is_top_n_clinched([80, 60, 50, 40], pct_reporting=0.9, n=4)


def test_top_n_clinched_false_zero_votes():
    assert not is_top_n_clinched([0, 0, 0, 0, 0], pct_reporting=0.9, n=4)


# ---------- top_n_clinched_indices (per-candidate -- real 2026 Alaska
# Senate primary case: NBC called Peltola/Sullivan individually well before
# the fight for the other two top-four spots resolved) ----------

def test_top_n_clinched_indices_locks_in_a_dominant_leader_before_the_field_settles():
    # Real-shaped Alaska Senate primary numbers (order: Peltola, Sullivan,
    # then six minor candidates still fighting for the other two spots).
    # 90% reporting, 83839 total: outstanding ≈ 9315. #5 (949) + outstanding
    # ≈ 10264 -- both #1 (39548) and #2 (38775) clear that easily and are
    # individually locked into the top four, regardless of how #3/#4/#5/...
    # ultimately shake out among themselves.
    votes = [39548, 38775, 2119, 1007, 949, 527, 461, 453]
    indices = top_n_clinched_indices(votes, pct_reporting=0.9, n=4)
    assert indices == [0, 1]


def test_top_n_clinched_indices_empty_when_even_the_leader_could_be_caught():
    # A close 5-way field where nobody individually clears the (n+1)th bar
    # yet -- must return nothing rather than guess who ends up in the top 4.
    votes = [30, 28, 26, 24, 22]
    assert top_n_clinched_indices(votes, pct_reporting=0.9, n=4) == []


def test_top_n_clinched_indices_returns_all_n_when_the_whole_group_is_decided():
    # Same numbers as test_top_n_clinched_when_fifth_place_cannot_catch_fourth
    # -- the whole-group case is just the special case where every one of
    # the top N individually clears the bar at once.
    votes = [80, 60, 50, 40, 10]
    assert set(top_n_clinched_indices(votes, pct_reporting=0.9, n=4)) == {0, 1, 2, 3}


def test_top_n_clinched_indices_returned_indices_reference_the_original_list_order():
    # Deliberately NOT pre-sorted -- indices must point back into this
    # exact input order (e.g. so a caller can zip them against a parallel
    # candidate-name list), not into some internally-sorted copy. Same real
    # numbers/reporting level as the dominant-leader test above, just
    # reshuffled -- Peltola/Sullivan sit at positions 1 and 3 here.
    votes = [2119, 39548, 1007, 38775, 949]  # Peltola/Sullivan at positions 1 and 3
    indices = top_n_clinched_indices(votes, pct_reporting=0.9, n=4)
    assert set(indices) == {1, 3}


def test_top_n_clinched_indices_empty_below_min_reporting():
    assert top_n_clinched_indices([39548, 38775, 2119, 1007, 949], pct_reporting=0.1, n=4) == []


def test_top_n_clinched_indices_empty_with_n_or_fewer_candidates():
    assert top_n_clinched_indices([80, 60, 50, 40], pct_reporting=0.9, n=4) == []


def test_is_top_n_clinched_stays_false_while_only_some_of_the_top_n_are_individually_clinched():
    votes = [39548, 38775, 2119, 1007, 949, 527, 461, 453]
    # Individual leaders clinched (2 of them), but not the whole group --
    # is_top_n_clinched (the all-or-nothing check) must still say False,
    # even though a caller using top_n_clinched_indices directly (see
    # routes_map._round_summary) would already show those two as advancing.
    assert not is_top_n_clinched(votes, pct_reporting=0.9, n=4)
    assert len(top_n_clinched_indices(votes, pct_reporting=0.9, n=4)) == 2


def test_top_two_clinched_matches_top_n_clinched_with_n_2():
    votes = [50, 30, 15, 5]
    assert is_top_two_clinched(votes, pct_reporting=0.9) == is_top_n_clinched(votes, pct_reporting=0.9, n=2)


# ---------- call_state ----------

def test_call_state_none_when_final():
    assert call_state([100, 50], pct_reporting=1.0, is_final=True) is None


def test_call_state_none_when_no_real_votes():
    assert call_state([0, 0], pct_reporting=None, is_final=False) is None


def test_call_state_none_for_uncontested_single_candidate():
    # Real bug caught live: a real, single-candidate race (Kansas Secretary
    # of State REP primary, 2026-08-18) at 100% reporting was showing "TOO
    # CLOSE TO CALL" -- nonsensical for a race with only one name on the
    # ballot. A lone real candidate is a certain, uncontested outcome, not
    # a call this function should ever weigh in on.
    assert call_state([265065], pct_reporting=1.0, is_final=False) is None


def test_call_state_clinched_when_mathematically_decided():
    assert call_state([80, 20], pct_reporting=0.9, is_final=False) == "clinched"


def test_call_state_too_early_below_min_reporting():
    assert call_state([100, 1], pct_reporting=0.10, is_final=False) == "too_early"


def test_call_state_too_early_at_zero_reporting_with_snapshot_rows():
    # A real edge case: a provider wrote a real 0-vote snapshot the moment
    # polls closed -- total_votes is 0, so this hits the "no real votes"
    # branch, not "too_early". Covered here to document that boundary.
    assert call_state([0, 0], pct_reporting=0.0, is_final=False) is None


def test_call_state_too_close_above_threshold_but_not_decided():
    assert call_state([55, 45], pct_reporting=0.9, is_final=False) == "too_close"


# ---------- clinched_from_records ----------

def test_clinched_from_records_prefers_statewide_rows():
    records = [
        _record("A", 80, county_fips=None, pct_reporting=0.9),
        _record("B", 20, county_fips=None, pct_reporting=0.9),
        # Per-county rows present too (shouldn't be double-counted since
        # real statewide rows exist and take precedence).
        _record("A", 40, county_fips="12001", pct_reporting=0.9),
        _record("B", 10, county_fips="12001", pct_reporting=0.9),
    ]
    assert clinched_from_records(records)


def test_clinched_from_records_sums_counties_when_no_statewide_row():
    records = [
        _record("A", 40, county_fips="12001", pct_reporting=0.9),
        _record("B", 10, county_fips="12001", pct_reporting=0.9),
        _record("A", 40, county_fips="12003", pct_reporting=0.9),
        _record("B", 10, county_fips="12003", pct_reporting=0.9),
    ]
    # Summed: A=80, B=20 at 90% reporting -- same as the clinched case above.
    assert clinched_from_records(records)


def test_clinched_from_records_false_for_close_race():
    records = [
        _record("A", 55, pct_reporting=0.9),
        _record("B", 45, pct_reporting=0.9),
    ]
    assert not clinched_from_records(records)


def test_clinched_from_records_empty_list_is_false():
    assert not clinched_from_records([])


# ---------- is_majority_clinched ----------

def test_is_majority_clinched_equivalent_to_plurality_clinch_with_two_candidates():
    # For a real two-candidate field, beating the only opponent (accounting
    # for outstanding votes) always implies clearing 50% too -- see the
    # function's own docstring. Runoff races are always ~2 candidates, so
    # this is the case that matters for them.
    votes = [80, 20]
    assert is_majority_clinched(votes, pct_reporting=0.9) == is_mathematically_clinched(votes, pct_reporting=0.9)


def test_is_majority_clinched_false_below_min_reporting_threshold():
    assert not is_majority_clinched([100_000, 100], pct_reporting=0.10)


def test_is_majority_clinched_false_when_plurality_clinched_but_no_real_majority():
    # A real regression this guards: a 3-candidate field where the leader is
    # unbeatable for 1st place (is_mathematically_clinched is True) but
    # hasn't crossed 50% of the real eventual total -- a majority-runoff
    # state still requires a runoff here, so this must be False even though
    # the plain plurality check already says "clinched". 90% reporting, 85
    # total so far, outstanding ~= 9.4: leader 40 beats 2nd place 25 by more
    # than that (plurality-clinched), but 40 is well short of half of the
    # ~94.4 eventual total (not majority-clinched).
    votes = [40, 25, 20]
    assert is_mathematically_clinched(votes, pct_reporting=0.9)
    assert not is_majority_clinched(votes, pct_reporting=0.9)


def test_is_majority_clinched_true_with_a_real_guaranteed_majority():
    # 90% reporting, 100 total so far -- outstanding ~= 11.1. Leader 60:
    # eventual total <= 111.1, so 60 > 55.6 (half of that) -- majority
    # guaranteed regardless of how the outstanding votes split.
    votes = [60, 25, 15]
    assert is_majority_clinched(votes, pct_reporting=0.9)


def test_is_majority_clinched_false_with_no_real_votes():
    assert not is_majority_clinched([0, 0], pct_reporting=0.9)


# ---------- clinched_leader_from_snapshots / clinched_advancers_from_snapshots ----------

def _cand(name):
    return SimpleNamespace(name=name)


def _snap(name, votes, pct_reporting=0.9):
    return SimpleNamespace(votes=votes, pct_reporting=pct_reporting, candidate=_cand(name))


def test_clinched_leader_from_snapshots_returns_none_for_empty_list():
    assert clinched_leader_from_snapshots([], require_majority=False) is None


def test_clinched_leader_from_snapshots_plurality_ignores_majority_requirement_with_two_candidates():
    snaps = [_snap("A", 80), _snap("B", 20)]
    leader = clinched_leader_from_snapshots(snaps, require_majority=True)
    assert leader is not None and leader.name == "A"


def test_clinched_leader_from_snapshots_returns_none_when_plurality_clinched_but_majority_required():
    # Same 3-candidate scenario as is_majority_clinched's own regression
    # test above, via the snapshot-shaped wrapper this time.
    snaps = [_snap("A", 40), _snap("B", 25), _snap("C", 20)]
    assert clinched_leader_from_snapshots(snaps, require_majority=True) is None
    # But the plain plurality check (require_majority=False) still clinches
    # A as the guaranteed 1st-place finisher.
    leader = clinched_leader_from_snapshots(snaps, require_majority=False)
    assert leader is not None and leader.name == "A"


def test_clinched_leader_from_snapshots_returns_the_real_majority_winner():
    snaps = [_snap("A", 60), _snap("B", 25), _snap("C", 15)]
    leader = clinched_leader_from_snapshots(snaps, require_majority=True)
    assert leader is not None and leader.name == "A"


def test_clinched_advancers_from_snapshots_returns_individually_clinched_candidates():
    # Same real regression clinched_advancers_from_snapshots wraps
    # top_n_clinched_indices to guard: a big early leader locks in their own
    # top-N spot before the fight for the remaining spot(s) resolves.
    snaps = [_snap("A", 70), _snap("B", 15), _snap("C", 14), _snap("D", 1)]
    names = {c.name for c in clinched_advancers_from_snapshots(snaps, 2)}
    assert names == {"A"}


def test_clinched_advancers_from_snapshots_empty_for_no_snapshots():
    assert clinched_advancers_from_snapshots([], 2) == []


# ---------- is_statewide_final ----------
#
# Uses a real in-memory SQLite session (matching tests/test_live_updater.py's
# convention) since this is a real DB-querying function, not a pure one.

def _make_db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _race_with_statewide_snapshots(db, rows):
    """rows: list of (votes, is_final) for a race's statewide (county_fips
    IS NULL) candidates. Returns the real race id."""
    db.add(State(fips="08", name="Colorado", abbr="CO", timezone_ids="America/Denver"))
    office = Office(type=OfficeType.GOVERNOR, state_fips="08", is_key_race=False)
    db.add(office)
    db.flush()
    race = Race(
        office_id=office.id, election_type=ElectionType.PRIMARY, party="REP",
        election_date=datetime(2026, 6, 30, tzinfo=timezone.utc).date(),
        status=RaceStatus.CALLED, is_runoff=False, is_rcv=False,
    )
    db.add(race)
    db.flush()
    for i, (votes, is_final) in enumerate(rows):
        candidate = Candidate(race_id=race.id, name=f"Candidate {i}", party="REP", withdrawn=False)
        db.add(candidate)
        db.flush()
        db.add(ResultSnapshot(
            race_id=race.id, county_fips=None, candidate_id=candidate.id, votes=votes, vote_pct=None,
            pct_reporting=1.0 if is_final else 0.95, timestamp=datetime.now(timezone.utc), is_final=is_final,
        ))
    db.commit()
    return race.id


def test_is_statewide_final_true_when_every_statewide_candidate_is_final():
    db = _make_db()
    race_id = _race_with_statewide_snapshots(db, [(500, True), (300, True)])
    assert is_statewide_final(db, race_id) is True


def test_is_statewide_final_false_when_any_statewide_candidate_is_not_final():
    # Real regression this guards: ingestion/finalize_stale_primaries.py
    # only ever flips is_final on the source's own winner/advanced call --
    # a losing candidate's statewide row can stay is_final=False even once
    # the race itself is genuinely decided. Requiring ALL candidates final
    # (not just the leader) is deliberate -- see the function's own
    # docstring on why routes_map.py trusts this as the authoritative
    # per-county override signal.
    db = _make_db()
    race_id = _race_with_statewide_snapshots(db, [(500, True), (300, False)])
    assert is_statewide_final(db, race_id) is False


def test_is_statewide_final_false_with_no_statewide_snapshots_at_all():
    db = _make_db()
    race_id = _race_with_statewide_snapshots(db, [])
    assert is_statewide_final(db, race_id) is False


# ---------- is_top_n_clinched_from_snapshots ----------
#
# Snapshot-shaped convenience wrapper around is_top_n_clinched -- these
# just confirm the DB-row unwrapping (picking a real pct_reporting, real
# votes) is correct; the underlying arithmetic is already covered by
# is_top_n_clinched's own tests above.

def _snapshots_with_votes(db, votes_and_pct):
    """rows: list of (votes, pct_reporting). Returns the real ResultSnapshot rows."""
    db.add(State(fips="02", name="Alaska", abbr="AK", timezone_ids="America/Anchorage"))
    office = Office(type=OfficeType.SENATE, state_fips="02", is_key_race=False)
    db.add(office)
    db.flush()
    race = Race(
        office_id=office.id, election_type=ElectionType.PRIMARY, party=None,
        election_date=datetime(2026, 8, 18, tzinfo=timezone.utc).date(),
        status=RaceStatus.LIVE, is_runoff=False, is_rcv=False,
    )
    db.add(race)
    db.flush()
    snapshots = []
    for i, (votes, pct_reporting) in enumerate(votes_and_pct):
        candidate = Candidate(race_id=race.id, name=f"Candidate {i}", party="REP", withdrawn=False)
        db.add(candidate)
        db.flush()
        snap = ResultSnapshot(
            race_id=race.id, county_fips=None, candidate_id=candidate.id, votes=votes, vote_pct=None,
            pct_reporting=pct_reporting, timestamp=datetime.now(timezone.utc), is_final=False,
        )
        db.add(snap)
        snapshots.append(snap)
    db.commit()
    return snapshots


def test_is_top_n_clinched_from_snapshots_true_once_whole_group_locked():
    db = _make_db()
    # 99% reporting leaves too little outstanding vote (~1.07) for E (5) to
    # ever catch D (8) for the 4th spot -- the whole top-4 is locked.
    snapshots = _snapshots_with_votes(db, [(70, 0.99), (10, 0.99), (9, 0.99), (8, 0.99), (5, 0.99)])
    assert is_top_n_clinched_from_snapshots(snapshots, 4) is True


def test_is_top_n_clinched_from_snapshots_false_while_nth_spot_still_contested():
    db = _make_db()
    snapshots = _snapshots_with_votes(db, [(70, 0.9), (10, 0.9), (9, 0.9), (8, 0.9), (7, 0.9)])
    assert is_top_n_clinched_from_snapshots(snapshots, 4) is False


def test_is_top_n_clinched_from_snapshots_false_with_no_snapshots():
    assert is_top_n_clinched_from_snapshots([], 2) is False


# ---------- _ak_extended_absentee_expected_votes_left ----------
#
# Real regression this guards (2026-08-20): Alaska's Senate/House precinct-
# ratio estimate showed ~1,000 real votes left (99.26% precincts reporting)
# while contemporaneous outside reporting (MSNBC) said ~80% reporting,
# because Alaska's own live feed explicitly flags these two federal
# offices as having an extended real absentee-ballot count window
# precinct-reporting doesn't capture. Primary real signal is Alaska's own
# live ballots-issued-vs-received statistics page (see
# alaska_client.outstanding_ballots); a static 2022 comparable-turnout
# baseline is only a real, disclosed fallback for when that page itself is
# unreachable -- see race_calling_service.py's own docstring on this
# function (moved here from routes_map.py 2026-08-22 so this app's own
# clinch decisions use the exact same correction as the live "expected
# votes left" display, not an independently-drifting copy).

def _ak_race(office_type=OfficeType.SENATE) -> Race:
    race = Race(id=1, office_id=1, election_type=ElectionType.PRIMARY, party=None, election_date=None)
    race.office = Office(state_fips="02", type=office_type)
    return race


def test_ak_extended_absentee_returns_none_for_non_alaska_race():
    race = Race(id=1, office_id=1, election_type=ElectionType.PRIMARY, party=None, election_date=None)
    race.office = Office(state_fips="12", type=OfficeType.SENATE)
    result = race_calling_service._ak_extended_absentee_expected_votes_left(
        db=None, race=race, total_votes_so_far=100, live_estimate=10
    )
    assert result is None


def test_ak_extended_absentee_returns_none_for_governor():
    # Alaska's own feed only flags Senate/House, never Governor.
    race = _ak_race(office_type=OfficeType.GOVERNOR)
    result = race_calling_service._ak_extended_absentee_expected_votes_left(
        db=None, race=race, total_votes_so_far=100, live_estimate=10
    )
    assert result is None


def test_ak_extended_absentee_adds_real_outstanding_ballots_to_the_live_estimate(monkeypatch):
    # Real, confirmed live figures (2026-08-21): 132,849 votes counted so
    # far, 996 real precinct-ratio remainder, 11,396 real ballots issued
    # but not yet even received (elections.alaska.gov's own live
    # statistics page) -- additive, not a duplicate of the precinct
    # remainder, since it's a genuinely different real pool of ballots.
    monkeypatch.setattr("app.services.race_calling_service._ak_outstanding_ballots", lambda: 11396)
    race = _ak_race()
    result = race_calling_service._ak_extended_absentee_expected_votes_left(
        db=None, race=race, total_votes_so_far=132849, live_estimate=996
    )
    assert result == 996 + 11396


def test_ak_extended_absentee_treats_missing_live_estimate_as_zero(monkeypatch):
    monkeypatch.setattr("app.services.race_calling_service._ak_outstanding_ballots", lambda: 11396)
    race = _ak_race()
    result = race_calling_service._ak_extended_absentee_expected_votes_left(
        db=None, race=race, total_votes_so_far=0, live_estimate=None
    )
    assert result == 11396


def test_ak_extended_absentee_returns_none_when_no_ballots_outstanding(monkeypatch):
    # Real, live data says nothing is outstanding -- never show a
    # redundant figure equal to (or smaller than) the live estimate.
    monkeypatch.setattr("app.services.race_calling_service._ak_outstanding_ballots", lambda: 0)
    race = _ak_race()
    result = race_calling_service._ak_extended_absentee_expected_votes_left(
        db=None, race=race, total_votes_so_far=132849, live_estimate=996
    )
    assert result is None


def test_ak_extended_absentee_falls_back_to_historical_baseline_when_statistics_page_unreachable(monkeypatch):
    # A real, disclosed degraded mode: the live statistics page fetch
    # failed and nothing was ever cached (None), so this falls back to the
    # cruder 2022 comparable-turnout baseline rather than showing nothing.
    monkeypatch.setattr("app.services.race_calling_service._ak_outstanding_ballots", lambda: None)
    monkeypatch.setattr(
        "app.services.turnout_service.project_expected_turnout_for_race", lambda db, race, year=2022: 188626
    )
    race = _ak_race()
    result = race_calling_service._ak_extended_absentee_expected_votes_left(
        db=None, race=race, total_votes_so_far=132849, live_estimate=996
    )
    assert result == 188626 - 132849


def test_ak_extended_absentee_fallback_returns_none_when_no_historical_data_either(monkeypatch):
    monkeypatch.setattr("app.services.race_calling_service._ak_outstanding_ballots", lambda: None)
    monkeypatch.setattr(
        "app.services.turnout_service.project_expected_turnout_for_race", lambda db, race, year=2022: None
    )
    race = _ak_race()
    result = race_calling_service._ak_extended_absentee_expected_votes_left(
        db=None, race=race, total_votes_so_far=100, live_estimate=10
    )
    assert result is None


def test_ak_extended_absentee_fallback_clamps_at_zero_never_negative(monkeypatch):
    monkeypatch.setattr("app.services.race_calling_service._ak_outstanding_ballots", lambda: None)
    monkeypatch.setattr(
        "app.services.turnout_service.project_expected_turnout_for_race", lambda db, race, year=2022: 100
    )
    race = _ak_race()
    result = race_calling_service._ak_extended_absentee_expected_votes_left(
        db=None, race=race, total_votes_so_far=999999, live_estimate=None
    )
    assert result == 0


# ---------- corrected_pct_reporting_for_clinch ----------

def test_corrected_pct_reporting_for_clinch_unchanged_for_non_alaska_race(monkeypatch):
    monkeypatch.setattr("app.services.race_calling_service._ak_outstanding_ballots", lambda: 999999)
    race = Race(id=1, office_id=1, election_type=ElectionType.PRIMARY, party=None, election_date=None)
    race.office = Office(state_fips="12", type=OfficeType.SENATE)
    snapshots = [SimpleNamespace(votes=100, pct_reporting=0.995, is_final=False)]
    result = race_calling_service.corrected_pct_reporting_for_clinch(db=None, race=race, snapshots=snapshots)
    assert result == 0.995


def test_corrected_pct_reporting_for_clinch_lowers_a_misleadingly_high_raw_figure(monkeypatch):
    # Real regression this guards (2026-08-22): the raw per-snapshot
    # pct_reporting (99.5%, Alaska's precinct-completion ratio) implies far
    # fewer outstanding votes than the real extended-absentee-corrected
    # figure -- a clinch decision using the raw one would prematurely
    # treat a small vote margin as safe.
    monkeypatch.setattr("app.services.race_calling_service._ak_outstanding_ballots", lambda: 12000)
    race = _ak_race()
    snapshots = [
        SimpleNamespace(votes=63910, pct_reporting=0.995, is_final=False),
        SimpleNamespace(votes=56766, pct_reporting=0.995, is_final=False),
        SimpleNamespace(votes=3235, pct_reporting=0.995, is_final=False),
    ]
    result = race_calling_service.corrected_pct_reporting_for_clinch(db=None, race=race, snapshots=snapshots)
    assert result is not None
    assert result < 0.995  # corrected downward, not left at the misleading raw figure


def test_corrected_pct_reporting_for_clinch_unchanged_when_race_is_final(monkeypatch):
    monkeypatch.setattr("app.services.race_calling_service._ak_outstanding_ballots", lambda: 12000)
    race = _ak_race()
    snapshots = [SimpleNamespace(votes=100, pct_reporting=0.995, is_final=True)]
    result = race_calling_service.corrected_pct_reporting_for_clinch(db=None, race=race, snapshots=snapshots)
    assert result == 0.995


def test_corrected_pct_reporting_for_clinch_returns_none_with_no_snapshots():
    race = _ak_race()
    assert race_calling_service.corrected_pct_reporting_for_clinch(db=None, race=race, snapshots=[]) is None


# ---------- best_snapshot_per_candidate ----------
#
# Real regression this guards (2026-08-22): ingestion/load_civicapi.py's own
# docstring assumed a later-inserted snapshot is always "fresher, more
# complete data" -- confirmed false live for 68 real races across ~20
# states, including Oregon's real US Senate primaries. Oregon's real GOP
# Senate primary winner, David Brock Smith, had a real, certified
# is_final=True/100%-reporting row from election night (2026-05-19 22:00)
# silently outranked by a later, incomplete 86%-reporting, non-final
# re-pull (2026-05-20 16:01) that merely carried a newer timestamp --
# civicAPI's own `last_updated` field does not always track real
# completeness. Picking "latest by timestamp" made an already-decided,
# certified race look undecided again months later.

def _authority_snap(candidate_id, votes, pct_reporting, is_final, timestamp):
    return SimpleNamespace(candidate_id=candidate_id, votes=votes, pct_reporting=pct_reporting, is_final=is_final, timestamp=timestamp)


def test_best_snapshot_prefers_an_earlier_final_row_over_a_later_incomplete_one():
    # The exact real Oregon shape: election-night final (100%, is_final)
    # followed by an incomplete, non-final re-pull with fewer votes.
    election_night = _authority_snap(1, 107953, 1.0, True, datetime(2026, 5, 19, 22, 0, tzinfo=timezone.utc))
    later_regressed = _authority_snap(1, 87863, 0.86, False, datetime(2026, 5, 20, 16, 1, tzinfo=timezone.utc))
    best = best_snapshot_per_candidate([election_night, later_regressed])
    assert best[1] is election_night


def test_best_snapshot_prefers_higher_pct_reporting_when_final_ties():
    # Both real, both is_final=True (e.g. a real recount correction) --
    # the one with more of the vote actually counted wins, not merely the
    # later timestamp.
    partial_final = _authority_snap(1, 148918, 0.784, True, datetime(2026, 6, 15, tzinfo=timezone.utc))
    complete_final = _authority_snap(1, 156084, 1.0, True, datetime(2026, 8, 1, tzinfo=timezone.utc))
    best = best_snapshot_per_candidate([partial_final, complete_final])
    assert best[1] is complete_final


def test_best_snapshot_never_prefers_a_null_vote_placeholder_row():
    # A seed/placeholder row with no real vote count must never outrank a
    # row with real data, regardless of its own is_final/pct_reporting.
    placeholder = _authority_snap(1, None, 1.0, True, datetime(2026, 6, 9, tzinfo=timezone.utc))
    real_data = _authority_snap(1, 148918, 0.784, True, datetime(2026, 6, 15, tzinfo=timezone.utc))
    best = best_snapshot_per_candidate([placeholder, real_data])
    assert best[1] is real_data


def test_best_snapshot_breaks_a_genuine_tie_with_the_later_timestamp():
    # Ordinary live-polling case: same completeness level, later one wins
    # -- this preserves the old "latest wins" behavior when nothing has
    # actually regressed.
    earlier = _authority_snap(1, 500, 0.5, False, datetime(2026, 8, 1, 10, 0, tzinfo=timezone.utc))
    later = _authority_snap(1, 600, 0.5, False, datetime(2026, 8, 1, 11, 0, tzinfo=timezone.utc))
    best = best_snapshot_per_candidate([earlier, later])
    assert best[1] is later


def test_best_snapshot_selection_is_independent_per_candidate():
    a1 = _authority_snap(1, 100, 0.9, False, datetime(2026, 8, 1, tzinfo=timezone.utc))
    a2 = _authority_snap(1, 50, 0.5, False, datetime(2026, 8, 2, tzinfo=timezone.utc))  # regressed for candidate 1
    b1 = _authority_snap(2, 80, 0.9, False, datetime(2026, 8, 1, tzinfo=timezone.utc))
    b2 = _authority_snap(2, 90, 0.95, False, datetime(2026, 8, 2, tzinfo=timezone.utc))  # genuinely improved for candidate 2
    best = best_snapshot_per_candidate([a1, a2, b1, b2])
    assert best[1] is a1


# ---------- reconcile_status_from_sourced_results ----------
#
# Real regression this guards (2026-08-22): Oregon's 2026 primaries have
# real, sourced, is_final=True statewide snapshots (loaded once via
# load_civicapi.py) but Race.status stayed stuck at UPCOMING forever,
# because Oregon has no entry in any configured live results provider --
# live_updater.poll_once is the only place Race.status ever changes, and it
# never runs for a race no provider covers. These tests use a real
# in-memory SQLite session (matching is_statewide_final's own convention
# above) since this reads/writes the Race row directly.

def _race_with_status(db, status, rows, *, state_abbr="CO", party="REP", is_runoff=False):
    """rows: list of (votes, is_final) for a race's statewide candidates.
    Returns the real Race object (status as given, not forced to CALLED --
    unlike _race_with_statewide_snapshots above)."""
    state_fips = {"CO": "08", "SC": "45"}[state_abbr]
    if db.query(State).filter(State.fips == state_fips).first() is None:
        db.add(State(fips=state_fips, name=state_abbr, abbr=state_abbr, timezone_ids="America/Denver"))
    office = Office(type=OfficeType.GOVERNOR, state_fips=state_fips, is_key_race=False)
    db.add(office)
    db.flush()
    race = Race(
        office_id=office.id, election_type=ElectionType.PRIMARY, party=party,
        election_date=datetime(2026, 5, 19, tzinfo=timezone.utc).date(),
        status=status, is_runoff=is_runoff, is_rcv=False,
    )
    db.add(race)
    db.flush()
    for i, (votes, is_final) in enumerate(rows):
        candidate = Candidate(race_id=race.id, name=f"Candidate {i}", party=party, withdrawn=False)
        db.add(candidate)
        db.flush()
        db.add(ResultSnapshot(
            race_id=race.id, county_fips=None, candidate_id=candidate.id, votes=votes, vote_pct=None,
            pct_reporting=1.0 if is_final else 0.95, timestamp=datetime(2026, 5, 20, tzinfo=timezone.utc),
            is_final=is_final,
        ))
    db.commit()
    return race


def test_reconcile_calls_a_stuck_race_with_real_sourced_final_data():
    db = _make_db()
    race = _race_with_status(db, RaceStatus.UPCOMING, [(142646, True), (111529, True)])

    result = reconcile_status_from_sourced_results(db, race)

    assert result == (RaceStatus.CALLED, race_calling_service.CallBasis.PROVIDER_FINAL)
    assert race.status == RaceStatus.CALLED
    assert race.call_basis == race_calling_service.CallBasis.PROVIDER_FINAL
    # SQLite round-trips a naive datetime (matches this app's existing
    # timestamp-storage convention elsewhere) -- the real data's own
    # timestamp, not "now", is what matters here.
    assert race.called_at == datetime(2026, 5, 20)


def test_reconcile_calls_a_math_clinched_race_with_no_sourced_final_flag():
    db = _make_db()
    race = _race_with_status(db, RaceStatus.UPCOMING, [(900, False), (100, False)])

    result = reconcile_status_from_sourced_results(db, race)

    assert result == (RaceStatus.CALLED, race_calling_service.CallBasis.MATH_CLINCHED)
    assert race.status == RaceStatus.CALLED


def test_reconcile_leaves_a_genuinely_undecided_race_live_not_called():
    db = _make_db()
    race = _race_with_status(db, RaceStatus.UPCOMING, [(510, False), (490, False)])

    result = reconcile_status_from_sourced_results(db, race)

    assert result == (RaceStatus.LIVE, None)
    assert race.status == RaceStatus.LIVE


def test_reconcile_requires_a_real_majority_in_a_majority_runoff_state():
    # Same real regression live_updater.poll_once's own requires_majority
    # guards against (2026-08-22, SC's real Aug 11 Senate special primary):
    # unbeatable-for-1st-place isn't the same as DECIDED in a majority-
    # runoff state -- a ~33% leader must not get called outright here.
    db = _make_db()
    race = _race_with_status(db, RaceStatus.UPCOMING, [(400, False), (350, False), (250, False)], state_abbr="SC")

    result = reconcile_status_from_sourced_results(db, race)

    assert result == (RaceStatus.LIVE, None)


def test_reconcile_never_touches_an_already_called_race():
    db = _make_db()
    race = _race_with_status(db, RaceStatus.CALLED, [(500, True), (300, True)])

    result = reconcile_status_from_sourced_results(db, race)

    assert result is None
    assert race.status == RaceStatus.CALLED


def test_reconcile_returns_none_with_no_statewide_snapshots_at_all():
    db = _make_db()
    race = _race_with_status(db, RaceStatus.UPCOMING, [])

    result = reconcile_status_from_sourced_results(db, race)

    assert result is None
    assert race.status == RaceStatus.UPCOMING


# ---------- reconcile_status_from_sourced_results: uncontested races ----------
#
# Real regression this guards (2026-08-22): Tennessee's real Bill Hagerty
# (Senate REP, unopposed) and Virginia's real Mark Warner (Senate DEM,
# unopposed) primaries -- both weeks past their real Aug 2026 primary dates
# with ZERO statewide ResultSnapshot rows ever sourced (no source bothers
# reporting vote totals for a race with no real contest) -- stayed stuck at
# LIVE forever, since every branch above requires at least some snapshot
# data to judge from. An uncontested race needs no vote data at all: with
# no real opponent, it's decided the instant polls close.

def _uncontested_race(db, *, election_date, status=RaceStatus.LIVE, state_abbr="TN", with_poll_close=True):
    """A real, single-active-candidate primary, optionally with a real
    PollClose row (state_fips/election_date) so effective_poll_close_dt
    has something to compute from."""
    state_fips = {"TN": "47", "VA": "51"}[state_abbr]
    if db.query(State).filter(State.fips == state_fips).first() is None:
        db.add(State(fips=state_fips, name=state_abbr, abbr=state_abbr, timezone_ids="America/New_York"))
    office = Office(type=OfficeType.SENATE, state_fips=state_fips, is_key_race=False)
    db.add(office)
    db.flush()
    race = Race(
        office_id=office.id, election_type=ElectionType.PRIMARY, party="REP",
        election_date=election_date, status=status, is_runoff=False, is_rcv=False,
    )
    db.add(race)
    db.flush()
    db.add(Candidate(race_id=race.id, name="Solo Candidate", party="REP", withdrawn=False))
    if with_poll_close:
        db.add(PollClose(
            state_fips=state_fips, election_date=election_date, local_close_time=time(20, 0),
            timezone="America/New_York", region_label=None, notes="test",
        ))
    db.commit()
    return race


def test_reconcile_calls_an_uncontested_race_at_poll_close_with_zero_vote_data():
    db = _make_db()
    race = _uncontested_race(db, election_date=datetime(2026, 8, 6, tzinfo=timezone.utc).date())

    result = reconcile_status_from_sourced_results(db, race)

    assert result == (RaceStatus.CALLED, race_calling_service.CallBasis.MATH_CLINCHED)
    assert race.status == RaceStatus.CALLED
    assert race.called_at is not None


def test_reconcile_calls_an_uncontested_race_instantly_before_its_own_poll_close():
    # User-directed standing rule (2026-09-02): real-world-decided the
    # moment filing closed, and this app now DOES special-case that
    # earlier moment for a genuinely uncontested race -- unlike every
    # other (contested) race, which still always reads UPCOMING before
    # its own poll close (see calendar_service.effective_status, left
    # unchanged), an uncontested race due next month projects as decided
    # today rather than waiting on an election day that can't actually
    # change its outcome.
    db = _make_db()
    far_future = datetime(2030, 1, 1, tzinfo=timezone.utc).date()
    race = _uncontested_race(db, election_date=far_future, status=RaceStatus.UPCOMING)

    result = reconcile_status_from_sourced_results(db, race)

    assert result == (RaceStatus.CALLED, race_calling_service.CallBasis.MATH_CLINCHED)
    assert race.status == RaceStatus.CALLED
    assert race.called_at is not None


def test_reconcile_calls_an_uncontested_race_even_with_no_real_poll_close_sourced():
    # The instant-uncontested call no longer depends on a real, sourced
    # PollClose row at all (unlike the general poll-close-gated path) --
    # being the only name on the ballot is the whole fact this needs.
    db = _make_db()
    race = _uncontested_race(
        db, election_date=datetime(2026, 8, 6, tzinfo=timezone.utc).date(), with_poll_close=False,
    )

    result = reconcile_status_from_sourced_results(db, race)

    assert result == (RaceStatus.CALLED, race_calling_service.CallBasis.MATH_CLINCHED)
    assert race.status == RaceStatus.CALLED


def test_reconcile_calls_an_uncontested_race_even_when_real_vote_data_exists():
    # Same real gap, different shape (2026-08-22, Wyoming's real Kenneth
    # Casner, uncontested Governor Democratic primary): a live provider DID
    # source real vote data here (unlike Tennessee/Virginia's zero-data
    # case above), but is_mathematically_clinched itself never fires for a
    # single-candidate field (it requires at least two candidates with
    # votes to compare) -- so the uncontested check must fire regardless of
    # whether real vote data happens to exist for the one real candidate.
    db = _make_db()
    race = _uncontested_race(db, election_date=datetime(2026, 8, 6, tzinfo=timezone.utc).date())
    candidate = race.candidates[0]
    db.add(ResultSnapshot(
        race_id=race.id, county_fips=None, candidate_id=candidate.id, votes=10706, vote_pct=None,
        pct_reporting=1.0, timestamp=datetime(2026, 8, 22, tzinfo=timezone.utc), is_final=False,
    ))
    db.commit()

    result = reconcile_status_from_sourced_results(db, race)

    assert result == (RaceStatus.CALLED, race_calling_service.CallBasis.MATH_CLINCHED)


def test_final_figures_of_a_first_round_that_goes_to_a_runoff_are_not_a_call():
    race = SimpleNamespace(is_runoff=False, election_date=date(2026, 11, 3), office=SimpleNamespace(state=SimpleNamespace(abbr="LA"), type=OfficeType.HOUSE))
    split = [SimpleNamespace(votes=v, winner=False) for v in (40_786, 39_126, 33_371)]
    assert race_calling_service._goes_to_runoff(race, split)
    assert not race_calling_service._goes_to_runoff(race, [SimpleNamespace(votes=v, winner=False) for v in (90, 10)])      # a majority wins outright
    race.is_runoff = True
    assert not race_calling_service._goes_to_runoff(race, split)
