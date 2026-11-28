"""Tests for general_candidate_derivation -- real query/filter behavior (which
candidates count as decided, per-office roster building), so these use a
real in-memory SQLite session via the app's actual models/Base, same
convention as tests/test_live_updater.py.
"""
from datetime import date, datetime, time, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.election import (
    Candidate,
    ElectionType,
    Office,
    OfficeType,
    PollClose,
    Race,
    RaceStatus,
    ResultSnapshot,
    State,
)
from app.services.general_candidate_derivation import derive_for_office, run_full_sweep

NOW = datetime(2026, 8, 20, 12, 0, tzinfo=timezone.utc)


def _make_db():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _state(db, fips, abbr, name=None):
    s = State(fips=fips, name=name or abbr, abbr=abbr, timezone_ids="America/New_York")
    db.add(s)
    db.commit()
    return s


def _office(db, state_fips, office_type=OfficeType.SENATE, district=None):
    o = Office(type=office_type, state_fips=state_fips, district=district, is_key_race=False)
    db.add(o)
    db.commit()
    return o


def _primary_race(db, office, party, is_runoff=False, status=RaceStatus.LIVE, election_date=date(2026, 8, 18)):
    r = Race(
        office_id=office.id, election_type=ElectionType.PRIMARY, party=party,
        election_date=election_date, status=status, is_runoff=is_runoff, is_rcv=False,
    )
    db.add(r)
    db.commit()
    return r


def _candidate(db, race, name, party, incumbent=False, withdrawn=False, photo_url=None):
    c = Candidate(race_id=race.id, name=name, party=party, incumbent=incumbent, withdrawn=withdrawn, photo_url=photo_url)
    db.add(c)
    db.commit()
    return c


def _snap(db, race, candidate, votes, county_fips=None, pct_reporting=0.9, is_final=False, winner=None, advanced=None):
    db.add(ResultSnapshot(
        race_id=race.id, county_fips=county_fips, candidate_id=candidate.id, votes=votes,
        vote_pct=None, pct_reporting=pct_reporting, timestamp=NOW, is_final=is_final,
        winner=winner, advanced=advanced,
    ))
    db.commit()


# ---------- sourced-final winner (existing behavior, unchanged) ----------

def test_derive_for_office_upserts_a_sourced_final_winner():
    db = _make_db()
    _state(db, "01", "AL")
    office = _office(db, "01")
    race = _primary_race(db, office, "REP", status=RaceStatus.CALLED)
    winner = _candidate(db, race, "Alice Real", "REP")
    _snap(db, race, winner, 1000, is_final=True, winner=True)

    stats = derive_for_office(db, office, dry_run=False)

    assert stats["candidates_added"] == 1
    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert general is not None
    assert stats["general_race_id"] == general.id
    assert [c.name for c in general.candidates] == ["Alice Real"]


def test_derive_for_office_carries_over_the_primary_candidates_real_photo(monkeypatch):
    # A nominee shouldn't lose their real, already-sourced headshot the
    # moment they reach the general roster.
    db = _make_db()
    _state(db, "01", "AL")
    office = _office(db, "01")
    race = _primary_race(db, office, "REP", status=RaceStatus.CALLED)
    from app.services import us_portrait_policy
    photo = "/static/images/portraits/reviewed-alice.png"
    monkeypatch.setattr(us_portrait_policy, "approved_paths", lambda: frozenset({photo}))
    winner = _candidate(db, race, "Alice Real", "REP", photo_url=photo)
    _snap(db, race, winner, 1000, is_final=True, winner=True)

    derive_for_office(db, office, dry_run=False)

    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert general.candidates[0].photo_url == photo


def test_derive_for_office_is_idempotent():
    db = _make_db()
    _state(db, "01", "AL")
    office = _office(db, "01")
    race = _primary_race(db, office, "REP", status=RaceStatus.CALLED)
    winner = _candidate(db, race, "Alice Real", "REP")
    _snap(db, race, winner, 1000, is_final=True, winner=True)

    derive_for_office(db, office, dry_run=False)
    stats2 = derive_for_office(db, office, dry_run=False)

    assert stats2["candidates_added"] == 0  # already there -- never double-added
    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert len(general.candidates) == 1


# ---------- math-clinch fallback: plain plurality state ----------

def test_derive_for_office_adds_math_clinched_winner_when_no_final_data_exists():
    db = _make_db()
    _state(db, "02", "AK")  # not a majority-runoff state
    # GOVERNOR, not the default SENATE -- Alaska's Senate/House get a real
    # extended-absentee pct_reporting correction (see race_calling_service.
    # corrected_pct_reporting_for_clinch) that does a live network fetch;
    # Governor is unaffected, keeping this test deterministic and offline.
    office = _office(db, "02", office_type=OfficeType.GOVERNOR)
    race = _primary_race(db, office, "REP", status=RaceStatus.CALLED)
    a = _candidate(db, race, "Leader", "REP")
    b = _candidate(db, race, "Trailer", "REP")
    _snap(db, race, a, 80, pct_reporting=0.9)  # no is_final, no winner flag -- MATH_CLINCHED only
    _snap(db, race, b, 20, pct_reporting=0.9)

    stats = derive_for_office(db, office, dry_run=False)

    assert stats["candidates_added"] == 1
    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert [c.name for c in general.candidates] == ["Leader"]


def test_derive_for_office_adds_nobody_when_not_yet_clinched():
    db = _make_db()
    _state(db, "02", "AK")
    office = _office(db, "02", office_type=OfficeType.GOVERNOR)  # see previous test's comment
    race = _primary_race(db, office, "REP", status=RaceStatus.LIVE)
    a = _candidate(db, race, "A", "REP")
    b = _candidate(db, race, "B", "REP")
    _snap(db, race, a, 55, pct_reporting=0.9)
    _snap(db, race, b, 45, pct_reporting=0.9)

    stats = derive_for_office(db, office, dry_run=False)

    assert stats["candidates_added"] == 0
    assert stats["general_race_id"] is None


# ---------- math-clinch fallback: majority-runoff state ----------

def test_derive_for_office_withholds_a_plurality_only_clinch_in_a_majority_runoff_state():
    # Real regression this guards: SC requires an outright majority to
    # avoid a runoff (runoff_states.py). A leader unbeatable for 1st place
    # but under 50% must NOT reach the general roster yet.
    db = _make_db()
    _state(db, "45", "SC")
    office = _office(db, "45")
    race = _primary_race(db, office, "REP", status=RaceStatus.CALLED)
    a = _candidate(db, race, "Leader", "REP")
    b = _candidate(db, race, "Second", "REP")
    c = _candidate(db, race, "Third", "REP")
    _snap(db, race, a, 40, pct_reporting=0.9)
    _snap(db, race, b, 25, pct_reporting=0.9)
    _snap(db, race, c, 20, pct_reporting=0.9)

    stats = derive_for_office(db, office, dry_run=False)

    assert stats["candidates_added"] == 0
    assert stats["general_race_id"] is None


def test_derive_for_office_adds_the_winner_once_a_real_majority_is_clinched():
    db = _make_db()
    _state(db, "45", "SC")
    office = _office(db, "45")
    race = _primary_race(db, office, "REP", status=RaceStatus.CALLED)
    a = _candidate(db, race, "Leader", "REP")
    b = _candidate(db, race, "Second", "REP")
    c = _candidate(db, race, "Third", "REP")
    _snap(db, race, a, 60, pct_reporting=0.9)
    _snap(db, race, b, 25, pct_reporting=0.9)
    _snap(db, race, c, 15, pct_reporting=0.9)

    derive_for_office(db, office, dry_run=False)

    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert [c.name for c in general.candidates] == ["Leader"]


def test_derive_for_office_a_runoff_races_own_winner_needs_no_majority_check():
    # A runoff race itself (is_runoff=True) is always ~2 candidates by
    # construction -- plain plurality decides it, no 50% test needed (see
    # is_majority_clinched's own docstring: the two checks are
    # mathematically identical there anyway).
    db = _make_db()
    _state(db, "45", "SC")
    office = _office(db, "45")
    first_round = _primary_race(db, office, "REP", status=RaceStatus.CALLED)
    _candidate(db, first_round, "Runoff Winner", "REP")
    _candidate(db, first_round, "Runoff Loser", "REP")

    runoff = _primary_race(db, office, "REP", is_runoff=True, status=RaceStatus.CALLED)
    winner = _candidate(db, runoff, "Runoff Winner", "REP")
    loser = _candidate(db, runoff, "Runoff Loser", "REP")
    _snap(db, runoff, winner, 70, pct_reporting=0.9)
    _snap(db, runoff, loser, 30, pct_reporting=0.9)

    derive_for_office(db, office, dry_run=False)

    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert [c.name for c in general.candidates] == ["Runoff Winner"]


# ---------- majority-runoff state: auto-creating the runoff race ----------
#
# Real regression this guards (2026-08-21): a majority-runoff-state party
# with no outright majority winner should get a real runoff Race
# auto-created and populated with the top two, but ONLY once the top two
# are themselves simultaneously, mathematically locked in (see
# race_calling_service.is_top_n_clinched_from_snapshots) AND a real,
# sourced runoff date already exists (see _real_runoff_poll_close) --
# never fabricated from a fixed days-after-primary offset. Modeled on SC's
# real 2026 US Senate special primary/runoff (Graham vs. Norman), whose
# real PollClose row is already loaded in ingestion/election_calendar.csv.

def _sc_senate_runoff_poll_close(db, office):
    pc = PollClose(
        state_fips=office.state_fips, election_date=date(2026, 8, 25),
        local_close_time=time(19, 0), timezone="America/New_York", region_label=None,
        notes=(
            "Runoff date for the SC US Senate special Republican primary "
            "(Graham vs. Norman) -- no candidate won a majority in the first round."
        ),
    )
    db.add(pc)
    db.commit()
    return pc


def test_derive_for_office_creates_a_runoff_once_top_two_locked_and_a_real_runoff_date_exists():
    db = _make_db()
    _state(db, "45", "SC")
    office = _office(db, "45")
    _sc_senate_runoff_poll_close(db, office)
    race = _primary_race(db, office, "REP", status=RaceStatus.LIVE)
    leader = _candidate(db, race, "Graham", "REP")
    second = _candidate(db, race, "Norman", "REP")
    third = _candidate(db, race, "Third", "REP")
    # 99% reporting leaves too little outstanding vote for Third to ever
    # catch Second for the 2nd spot -- the top two are locked -- while the
    # Leader still stays well under a real 50% majority.
    _snap(db, race, leader, 450, pct_reporting=0.99)
    _snap(db, race, second, 350, pct_reporting=0.99)
    _snap(db, race, third, 200, pct_reporting=0.99)

    stats = derive_for_office(db, office, dry_run=False)

    assert stats["candidates_added"] == 0
    assert stats["general_race_id"] is None
    assert len(stats["runoff_race_ids"]) == 1
    runoff = db.query(Race).filter(Race.id == stats["runoff_race_ids"][0]).one()
    assert runoff.is_runoff is True
    assert runoff.election_type == ElectionType.PRIMARY
    assert runoff.election_date == date(2026, 8, 25)  # the real, sourced date -- never a guessed offset
    assert {c.name for c in runoff.candidates} == {"Graham", "Norman"}


def test_derive_for_office_withholds_the_runoff_while_the_second_spot_is_still_contested():
    db = _make_db()
    _state(db, "45", "SC")
    office = _office(db, "45")
    _sc_senate_runoff_poll_close(db, office)
    race = _primary_race(db, office, "REP", status=RaceStatus.LIVE)
    leader = _candidate(db, race, "Graham", "REP")
    second = _candidate(db, race, "Norman", "REP")
    third = _candidate(db, race, "Third", "REP")
    # Second and Third are still close enough, relative to the outstanding
    # vote at 90% reporting, that the 2nd spot isn't locked in yet.
    _snap(db, race, leader, 40, pct_reporting=0.9)
    _snap(db, race, second, 25, pct_reporting=0.9)
    _snap(db, race, third, 20, pct_reporting=0.9)

    stats = derive_for_office(db, office, dry_run=False)

    assert stats["runoff_race_ids"] == []
    assert db.query(Race).filter(Race.office_id == office.id, Race.is_runoff.is_(True)).first() is None


def test_derive_for_office_never_fabricates_a_runoff_date_when_none_is_sourced():
    db = _make_db()
    _state(db, "45", "SC")
    office = _office(db, "45")
    # No PollClose row loaded at all -- unlike the fixture above.
    race = _primary_race(db, office, "REP", status=RaceStatus.LIVE)
    leader = _candidate(db, race, "Graham", "REP")
    second = _candidate(db, race, "Norman", "REP")
    third = _candidate(db, race, "Third", "REP")
    _snap(db, race, leader, 450, pct_reporting=0.99)
    _snap(db, race, second, 350, pct_reporting=0.99)
    _snap(db, race, third, 200, pct_reporting=0.99)

    stats = derive_for_office(db, office, dry_run=False)

    assert stats["runoff_race_ids"] == []
    assert db.query(Race).filter(Race.office_id == office.id, Race.is_runoff.is_(True)).first() is None


def test_derive_for_office_dry_run_never_writes_a_runoff_race():
    db = _make_db()
    _state(db, "45", "SC")
    office = _office(db, "45")
    _sc_senate_runoff_poll_close(db, office)
    race = _primary_race(db, office, "REP", status=RaceStatus.LIVE)
    leader = _candidate(db, race, "Graham", "REP")
    second = _candidate(db, race, "Norman", "REP")
    third = _candidate(db, race, "Third", "REP")
    _snap(db, race, leader, 450, pct_reporting=0.99)
    _snap(db, race, second, 350, pct_reporting=0.99)
    _snap(db, race, third, 200, pct_reporting=0.99)

    stats = derive_for_office(db, office, dry_run=True)

    assert stats["runoff_race_ids"] == []
    assert db.query(Race).filter(Race.office_id == office.id, Race.is_runoff.is_(True)).first() is None


def test_derive_for_office_never_duplicates_the_runoff_race_on_a_later_call():
    # Once a party's own runoff race exists, later calls treat IT as the
    # party's source_race for deciding its own eventual winner (same as
    # test_derive_for_office_a_runoff_races_own_winner_needs_no_majority_check)
    # instead of re-running the creation path -- so a second call reports
    # no new runoff id, and the real runoff race is never duplicated.
    db = _make_db()
    _state(db, "45", "SC")
    office = _office(db, "45")
    _sc_senate_runoff_poll_close(db, office)
    race = _primary_race(db, office, "REP", status=RaceStatus.LIVE)
    leader = _candidate(db, race, "Graham", "REP")
    second = _candidate(db, race, "Norman", "REP")
    third = _candidate(db, race, "Third", "REP")
    _snap(db, race, leader, 450, pct_reporting=0.99)
    _snap(db, race, second, 350, pct_reporting=0.99)
    _snap(db, race, third, 200, pct_reporting=0.99)

    stats1 = derive_for_office(db, office, dry_run=False)
    stats2 = derive_for_office(db, office, dry_run=False)

    assert len(stats1["runoff_race_ids"]) == 1
    assert stats2["runoff_race_ids"] == []
    runoffs = db.query(Race).filter(Race.office_id == office.id, Race.is_runoff.is_(True)).all()
    assert len(runoffs) == 1
    assert len(runoffs[0].candidates) == 2


# ---------- blanket primary: per-candidate top-N clinching ----------
#
# User-directed standing rule (2026-08-22): a blanket primary's advancers
# reach the GENERAL roster one at a time, as each individually clinches
# their own top-N spot -- the same real-arithmetic, per-candidate check
# the live UI's own badge already uses (see race_calling_service.
# top_n_clinched_indices's own docstring), not gated on the entire top-N
# group resolving together. Confirmed against the real 2026 Alaska Senate
# top-four blanket primary: Mary Peltola and Dan Sullivan's own top-two
# spots were individually unbeatable well before the fight for the 3rd/4th
# spot, among a crowded single-digit field, resolved -- withholding the
# roster on the whole group left two already-certain advancers off the
# ballot for no real reason. See _math_clinched_advancers's own docstring
# for the distinct, since-fixed pct_reporting bug (not a grouping bug)
# this rule was originally built to guard against.

def test_derive_for_office_adds_an_individually_clinched_leader_while_the_bottom_of_top_n_is_still_contested():
    db = _make_db()
    _state(db, "02", "AK")
    # GOVERNOR, not the default SENATE -- Alaska's Senate/House get a real
    # extended-absentee pct_reporting correction (see race_calling_service.
    # corrected_pct_reporting_for_clinch) that does a live network fetch;
    # Governor is unaffected (and still a real top-4 blanket primary,
    # BLANKET_PRIMARY_ADVANCE_COUNT is keyed by state, not office type),
    # keeping this test deterministic and offline.
    office = _office(db, "02", office_type=OfficeType.GOVERNOR)
    race = _primary_race(db, office, party=None, status=RaceStatus.LIVE)  # blanket: party is None
    # The dominant leader's own top-4 spot is individually unbeatable
    # immediately (70 vs. a 19-vote bound) -- but the fight for the 4th
    # spot (d vs. e) is still genuinely open given the outstanding vote,
    # so only the safe leader should reach the roster this round.
    a = _candidate(db, race, "Dominant Leader", "REP")
    b = _candidate(db, race, "B", "DEM")
    c = _candidate(db, race, "C", "REP")
    d = _candidate(db, race, "D", "DEM")
    e = _candidate(db, race, "E", "REP")
    f = _candidate(db, race, "F", "DEM")
    _snap(db, race, a, 70, pct_reporting=0.9)
    _snap(db, race, b, 10, pct_reporting=0.9)
    _snap(db, race, c, 9, pct_reporting=0.9)
    _snap(db, race, d, 8, pct_reporting=0.9)
    _snap(db, race, e, 7, pct_reporting=0.9)
    _snap(db, race, f, 6, pct_reporting=0.9)

    stats = derive_for_office(db, office, dry_run=False)

    assert stats["candidates_added"] == 1
    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert {c.name for c in general.candidates} == {"Dominant Leader"}


def test_derive_for_office_adds_the_top_two_of_a_top_four_while_the_last_two_spots_are_still_contested():
    # The real shape this rule was written for: two clear leaders (roughly
    # Alaska Senate 2026's real Peltola/Sullivan ~48%/~42% split) with an
    # unresolved scrum for the remaining two spots among several minor
    # candidates bunched close together.
    db = _make_db()
    _state(db, "02", "AK")
    office = _office(db, "02", office_type=OfficeType.GOVERNOR)  # see previous test's comment
    race = _primary_race(db, office, party=None, status=RaceStatus.LIVE)
    a = _candidate(db, race, "Leader One", "DEM")
    b = _candidate(db, race, "Leader Two", "REP")
    c = _candidate(db, race, "C", "REP")
    d = _candidate(db, race, "D", "DEM")
    e = _candidate(db, race, "E", "REP")
    f = _candidate(db, race, "F", "DEM")
    _snap(db, race, a, 48, pct_reporting=0.9)
    _snap(db, race, b, 42, pct_reporting=0.9)
    _snap(db, race, c, 3, pct_reporting=0.9)
    _snap(db, race, d, 3, pct_reporting=0.9)
    _snap(db, race, e, 2, pct_reporting=0.9)
    _snap(db, race, f, 2, pct_reporting=0.9)

    stats = derive_for_office(db, office, dry_run=False)

    assert stats["candidates_added"] == 2
    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert {c.name for c in general.candidates} == {"Leader One", "Leader Two"}


def test_derive_for_office_prunes_a_blanket_advancer_no_longer_individually_clinched():
    # An advancer added on an earlier call must not survive if a later
    # call's real data shows their own spot is no longer clinched (the
    # pruning check now runs every call, not just when nobody newly
    # clinches -- see derive_for_office's own blanket-primary loop).
    db = _make_db()
    _state(db, "02", "AK")
    office = _office(db, "02", office_type=OfficeType.GOVERNOR)
    race = _primary_race(db, office, party=None, status=RaceStatus.LIVE)
    a = _candidate(db, race, "Dominant Leader", "REP")
    b = _candidate(db, race, "B", "DEM")
    c = _candidate(db, race, "C", "REP")
    d = _candidate(db, race, "D", "DEM")
    e = _candidate(db, race, "E", "REP")
    _snap(db, race, a, 70, pct_reporting=0.9)
    _snap(db, race, b, 10, pct_reporting=0.9)
    _snap(db, race, c, 9, pct_reporting=0.9)
    _snap(db, race, d, 8, pct_reporting=0.9)
    _snap(db, race, e, 7, pct_reporting=0.9)

    stats1 = derive_for_office(db, office, dry_run=False)
    assert stats1["candidates_added"] == 1
    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert {c.name for c in general.candidates} == {"Dominant Leader"}

    # A late-breaking correction narrows the leader's own margin below the
    # clinch threshold (e.g. a corrected pct_reporting widening the real
    # outstanding-vote pool) -- their own spot is no longer safe.
    for snap in db.query(ResultSnapshot).filter(ResultSnapshot.race_id == race.id).all():
        snap.pct_reporting = 0.5

    stats2 = derive_for_office(db, office, dry_run=False)

    assert stats2["blanket_advancers_pruned"] == 1
    db.refresh(general)
    assert {c.name for c in general.candidates} == set()


def test_derive_for_office_adds_the_whole_blanket_top_n_group_once_simultaneously_locked_in():
    db = _make_db()
    _state(db, "02", "AK")
    office = _office(db, "02", office_type=OfficeType.GOVERNOR)  # see previous test's comment
    race = _primary_race(db, office, party=None, status=RaceStatus.LIVE)  # blanket: party is None
    # A wider gap between D (4th) and E (5th), at 99% reporting, leaves too
    # little outstanding vote for E to ever catch D -- the whole top-4
    # group is now simultaneously, mathematically locked in.
    a = _candidate(db, race, "Dominant Leader", "REP")
    b = _candidate(db, race, "B", "DEM")
    c = _candidate(db, race, "C", "REP")
    d = _candidate(db, race, "D", "DEM")
    e = _candidate(db, race, "E", "REP")
    f = _candidate(db, race, "F", "DEM")
    _snap(db, race, a, 70, pct_reporting=0.99)
    _snap(db, race, b, 10, pct_reporting=0.99)
    _snap(db, race, c, 9, pct_reporting=0.99)
    _snap(db, race, d, 8, pct_reporting=0.99)
    _snap(db, race, e, 5, pct_reporting=0.99)
    _snap(db, race, f, 4, pct_reporting=0.99)

    stats = derive_for_office(db, office, dry_run=False)

    assert stats["candidates_added"] == 4
    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert {c.name for c in general.candidates} == {"Dominant Leader", "B", "C", "D"}


def test_derive_for_office_final_blanket_primary_ignores_the_live_safety_margin():
    # Real, confirmed gap this closes (2026-09-02): Alaska's real 2026
    # Senate primary reached is_final=True/100% reporting with a real
    # 109-vote margin at the 4th/5th cutoff in a ~166,000-vote race --
    # far too small to clear clinched_advancers_from_snapshots's own
    # UNCOUNTED_BALLOT_SAFETY_MARGIN floor (0.5% of total votes, built for
    # a STILL-COUNTING race), so the 4th real advancer never got added to
    # the GENERAL roster at all even once the race was fully certified.
    # A final/certified result needs zero safety margin -- just the real
    # top-N by certified vote count.
    db = _make_db()
    _state(db, "02", "AK")
    office = _office(db, "02", office_type=OfficeType.SENATE)
    race = _primary_race(db, office, party=None, status=RaceStatus.CALLED)
    a = _candidate(db, race, "Mary Peltola", "DEM")
    b = _candidate(db, race, "Dan S. Sullivan", "REP")
    c = _candidate(db, race, "Daniel J. Sullivan Jr.", "REP")
    d = _candidate(db, race, "David Leslie", "DEM")
    e = _candidate(db, race, "Gerald Heikes", "REP")
    _snap(db, race, a, 82244, pct_reporting=1.0, is_final=True)
    _snap(db, race, b, 68726, pct_reporting=1.0, is_final=True)
    _snap(db, race, c, 4107, pct_reporting=1.0, is_final=True)
    _snap(db, race, d, 1850, pct_reporting=1.0, is_final=True)  # 4th, real 109-vote margin over 5th
    _snap(db, race, e, 1741, pct_reporting=1.0, is_final=True)  # 5th -- must NOT be included

    stats = derive_for_office(db, office, dry_run=False)

    assert stats["candidates_added"] == 4
    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    names = {c.name for c in general.candidates}
    assert names == {"Mary Peltola", "Dan S. Sullivan", "Daniel J. Sullivan Jr.", "David Leslie"}
    assert "Gerald Heikes" not in names


def test_derive_for_office_a_withdrawn_advancers_place_goes_to_the_next_finisher_and_stays_there():
    # Alaska's top-four rule: when an advancer withdraws (David Leslie, Sept 1, 2026) the next-highest finisher (Gerald Heikes) takes the place. Once the withdrawal is recorded on the GENERAL roster, a
    # later sweep must keep the replacement, not prune him as a non-advancer.
    db = _make_db()
    _state(db, "02", "AK")
    office = _office(db, "02", office_type=OfficeType.SENATE)
    race = _primary_race(db, office, party=None, status=RaceStatus.CALLED)
    cands = {n: _candidate(db, race, n, p) for n, p in (("Mary Peltola", "DEM"), ("Dan S. Sullivan", "REP"), ("Daniel J. Sullivan Jr.", "REP"), ("David Leslie", "DEM"), ("Gerald Heikes", "REP"))}
    for name, votes in (("Mary Peltola", 82244), ("Dan S. Sullivan", 68726), ("Daniel J. Sullivan Jr.", 4107), ("David Leslie", 1850), ("Gerald Heikes", 1741)):
        _snap(db, race, cands[name], votes, pct_reporting=1.0, is_final=True)
    derive_for_office(db, office, dry_run=False)
    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    next(c for c in general.candidates if c.name == "David Leslie").withdrawn = True
    db.commit()
    for _ in range(2):                                                                         # repeated sweeps are stable
        derive_for_office(db, office, dry_run=False)
        db.refresh(general)
        active = {c.name for c in general.candidates if not c.withdrawn}
        assert active == {"Mary Peltola", "Dan S. Sullivan", "Daniel J. Sullivan Jr.", "Gerald Heikes"}


def test_derive_for_office_final_blanket_primary_includes_a_genuine_tie_at_the_cutoff():
    db = _make_db()
    _state(db, "02", "AK")
    office = _office(db, "02", office_type=OfficeType.SENATE)
    race = _primary_race(db, office, party=None, status=RaceStatus.CALLED)
    a = _candidate(db, race, "A", "DEM")
    b = _candidate(db, race, "B", "REP")
    c = _candidate(db, race, "C", "REP")
    d = _candidate(db, race, "D", "DEM")
    e = _candidate(db, race, "E", "REP")
    _snap(db, race, a, 800, pct_reporting=1.0, is_final=True)
    _snap(db, race, b, 600, pct_reporting=1.0, is_final=True)
    _snap(db, race, c, 500, pct_reporting=1.0, is_final=True)
    _snap(db, race, d, 300, pct_reporting=1.0, is_final=True)  # genuinely tied for the 4th spot
    _snap(db, race, e, 300, pct_reporting=1.0, is_final=True)  # genuinely tied for the 4th spot

    stats = derive_for_office(db, office, dry_run=False)

    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert {c.name for c in general.candidates} == {"A", "B", "C", "D", "E"}
    assert stats["candidates_added"] == 5


def test_derive_for_office_unions_sourced_final_and_math_clinched_blanket_advancers():
    db = _make_db()
    _state(db, "02", "AK")
    office = _office(db, "02", office_type=OfficeType.GOVERNOR)  # see earlier test's comment
    race = _primary_race(db, office, party=None, status=RaceStatus.CALLED)
    # 99% reporting (rather than 90%) so the outstanding vote is too small
    # for E to catch D for the 4th spot -- the whole top-4 group (a, b, c,
    # d) is simultaneously locked in, satisfying the new all-or-nothing
    # gate, same as the dedicated test above.
    a = _candidate(db, race, "Sourced Final Advancer", "REP")
    b = _candidate(db, race, "Math Clinched Advancer", "DEM")
    c = _candidate(db, race, "C", "REP")
    d = _candidate(db, race, "D", "DEM")
    e = _candidate(db, race, "E", "REP")
    _snap(db, race, a, 40, pct_reporting=0.99, is_final=True, advanced=True)
    _snap(db, race, b, 35, pct_reporting=0.99)
    _snap(db, race, c, 10, pct_reporting=0.99)
    _snap(db, race, d, 9, pct_reporting=0.99)
    _snap(db, race, e, 6, pct_reporting=0.99)

    derive_for_office(db, office, dry_run=False)

    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    names = {c.name for c in general.candidates}
    assert names == {"Sourced Final Advancer", "Math Clinched Advancer", "C", "D"}


# ---------- uncontested primary (no vote data at all) ----------

def test_derive_for_office_advances_the_sole_active_candidate_when_uncontested():
    db = _make_db()
    _state(db, "51", "VA")
    office = _office(db, "51")
    race = _primary_race(db, office, "DEM", status=RaceStatus.UPCOMING)
    _candidate(db, race, "Unopposed Nominee", "DEM")

    derive_for_office(db, office, dry_run=False)

    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert [c.name for c in general.candidates] == ["Unopposed Nominee"]


# ---------- perf guard: UPCOMING races never trigger a snapshot query ----------

def test_derive_for_office_skips_math_clinch_check_for_upcoming_races():
    db = _make_db()
    _state(db, "02", "AK")
    office = _office(db, "02")
    race = _primary_race(db, office, "REP", status=RaceStatus.UPCOMING)
    _candidate(db, race, "A", "REP")
    _candidate(db, race, "B", "REP")
    # No ResultSnapshot rows at all -- an UPCOMING race has never been
    # polled (see live_updater.poll_once), so there's provably nothing to
    # clinch. Two active candidates means the "uncontested" fallback
    # doesn't fire either -- correctly nobody reaches the general yet.

    stats = derive_for_office(db, office, dry_run=False)

    assert stats["candidates_added"] == 0
    assert stats["general_race_id"] is None


# ---------- no primaries at all for this office ----------

def test_derive_for_office_returns_empty_stats_with_no_primaries():
    db = _make_db()
    _state(db, "01", "AL")
    office = _office(db, "01")

    stats = derive_for_office(db, office, dry_run=False)

    assert stats == {
        "general_races_touched": 0, "candidates_added": 0, "general_race_id": None,
        "general_race_status": None, "general_race_call_basis": None, "runoff_race_ids": [],
        "blanket_advancers_pruned": 0, "superseded_candidates_pruned": 0,
    }


# ---------- run_full_sweep ----------
#
# Real regression this guards (2026-08-21): a race that's already CALLED
# and fully done reporting is never revisited by live_updater's polling
# loop again, so a race that became CALLED before this whole feature
# existed (or while the server process was down) never gets a live poll
# cycle to trigger derive_for_office on its own -- confirmed live: 13 of
# Florida's 25 called-primary offices had never had a GENERAL roster built
# for exactly this reason. run_full_sweep (called once per server boot,
# see app/main.py's lifespan) is what catches these up.

def test_run_full_sweep_backfills_an_already_called_race_missed_by_live_polling():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)

    db = session_factory()
    _state(db, "12", "FL")
    office = _office(db, "12", office_type=OfficeType.SENATE)
    race = _primary_race(db, office, "REP", status=RaceStatus.CALLED)
    winner = _candidate(db, race, "Ashley Moody", "REP")
    loser = _candidate(db, race, "Chris Gleason", "REP")
    # Florida's own scrapers never emit is_final=True (see
    # race_calling_service.py's module docstring) -- this is a real
    # math-clinched call, not a sourced-final one, same as the real Florida
    # data this regression is modeled on. Both real candidates need a real
    # statewide row -- is_mathematically_clinched needs at least two real
    # vote totals to compare.
    _snap(db, race, winner, 1320048, pct_reporting=1.0)
    _snap(db, race, loser, 227843, pct_reporting=1.0)
    office_id = office.id
    db.close()

    stats = run_full_sweep(session_factory)

    assert stats["candidates_added"] == 1
    verify_db = session_factory()
    general = (
        verify_db.query(Race)
        .filter(Race.office_id == office_id, Race.election_type == ElectionType.GENERAL)
        .first()
    )
    assert [c.name for c in general.candidates] == ["Ashley Moody"]
    verify_db.close()


# ---------- HOUSE_SPECIAL: never fabricates a general race's date ----------
#
# Real regression this guards (2026-08-21): a special election's general is
# scheduled independently by the state/governor, not guaranteed to land on
# the regular Nov 3 midterm date the way an ordinary House seat's does
# (CA-14, GA-13/14, and TX-18's real 2026 specials all ran on their own,
# individually-set real dates). Confirmed live: Florida's real HOUSE_SPECIAL
# district 20 had two real CALLED primaries but no general race at all yet.

def test_derive_for_office_never_fabricates_a_date_for_a_house_special_general():
    db = _make_db()
    _state(db, "12", "FL")
    office = _office(db, "12", office_type=OfficeType.HOUSE_SPECIAL, district="20")
    race = _primary_race(db, office, "REP", status=RaceStatus.CALLED)
    a = _candidate(db, race, "A", "REP")
    b = _candidate(db, race, "B", "REP")
    _snap(db, race, a, 1320048, pct_reporting=1.0)
    _snap(db, race, b, 227843, pct_reporting=1.0)

    stats = derive_for_office(db, office, dry_run=False)

    assert stats["candidates_added"] == 0
    assert stats["general_race_id"] is None
    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert general is None  # never created with a guessed date


def test_derive_for_office_populates_an_already_sourced_house_special_general():
    db = _make_db()
    _state(db, "12", "FL")
    office = _office(db, "12", office_type=OfficeType.HOUSE_SPECIAL, district="20")
    race = _primary_race(db, office, "REP", status=RaceStatus.CALLED)
    a = _candidate(db, race, "A", "REP")
    b = _candidate(db, race, "B", "REP")
    _snap(db, race, a, 1320048, pct_reporting=1.0)
    _snap(db, race, b, 227843, pct_reporting=1.0)
    # A real, already-sourced general race with its own real (non-Nov-3)
    # special-election date -- e.g. loaded from races_candidates.csv.
    general = Race(
        office_id=office.id, election_type=ElectionType.GENERAL, party=None,
        election_date=date(2026, 4, 1), status=RaceStatus.UPCOMING, is_runoff=False, is_rcv=False,
    )
    db.add(general)
    db.commit()

    stats = derive_for_office(db, office, dry_run=False)

    assert stats["candidates_added"] == 1
    assert stats["general_race_id"] == general.id
    db.refresh(general)
    assert general.election_date == date(2026, 4, 1)  # untouched
    assert [c.name for c in general.candidates] == ["A"]


# ---------- a later non-runoff primary supersedes an earlier one ----------
#
# Real regression this guards (2026-08-22, Alabama's real 2026 mid-decade
# redistricting): Districts 1/2/6/7 each got a real Aug 11 "special primary"
# do-over after the Supreme Court reinstated a different congressional map,
# replacing the original May/June primary's own nominee -- e.g. District 2's
# real Republican nominee is Rhett Marques (won the Aug 11 special), not
# Hampton Harris (the now-superseded May primary's own real, uncontested
# winner). Confirmed live: Harris had already reached the GENERAL race via
# an earlier run and was never removed once Marques's real special-election
# win came in, leaving a 3-candidate two-party general.

def test_derive_for_office_prefers_the_later_non_runoff_primary_as_source():
    db = _make_db()
    _state(db, "01", "AL")
    office = _office(db, "01")
    nonbinding = _primary_race(db, office, "REP", status=RaceStatus.CALLED, election_date=date(2026, 6, 16))
    harris1 = _candidate(db, nonbinding, "Hampton Harris", "REP")
    _snap(db, nonbinding, harris1, 100, pct_reporting=1.0, is_final=True, winner=True)
    special = _primary_race(db, office, "REP", status=RaceStatus.CALLED, election_date=date(2026, 8, 11))
    marques = _candidate(db, special, "Rhett Marques", "REP")
    harris2 = _candidate(db, special, "Hampton Harris", "REP")
    _snap(db, special, marques, 16411, pct_reporting=1.0, is_final=True, winner=True)
    _snap(db, special, harris2, 7100, pct_reporting=1.0, is_final=True, winner=False)

    derive_for_office(db, office, dry_run=False)

    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert [c.name for c in general.candidates] == ["Rhett Marques"]


def test_derive_for_office_prunes_a_stale_nominee_once_a_later_primary_supersedes_them():
    db = _make_db()
    _state(db, "01", "AL")
    office = _office(db, "01")
    nonbinding = _primary_race(db, office, "REP", status=RaceStatus.CALLED, election_date=date(2026, 6, 16))
    harris1 = _candidate(db, nonbinding, "Hampton Harris", "REP")
    _snap(db, nonbinding, harris1, 100, pct_reporting=1.0, is_final=True, winner=True)

    # First run: only the nonbinding primary exists yet -- Harris correctly
    # reaches the GENERAL race (matches what really happened live, before
    # Alabama's Aug 11 special primary existed in this app's own data).
    derive_for_office(db, office, dry_run=False)
    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert [c.name for c in general.candidates] == ["Hampton Harris"]

    # Second run: the real Aug 11 special primary has since been loaded,
    # and Marques -- not Harris -- really won it.
    special = _primary_race(db, office, "REP", status=RaceStatus.CALLED, election_date=date(2026, 8, 11))
    marques = _candidate(db, special, "Rhett Marques", "REP")
    harris2 = _candidate(db, special, "Hampton Harris", "REP")
    _snap(db, special, marques, 16411, pct_reporting=1.0, is_final=True, winner=True)
    _snap(db, special, harris2, 7100, pct_reporting=1.0, is_final=True, winner=False)

    stats2 = derive_for_office(db, office, dry_run=False)

    assert stats2["superseded_candidates_pruned"] == 1
    db.refresh(general)
    assert [c.name for c in general.candidates] == ["Rhett Marques"]


def test_derive_for_office_never_prunes_a_candidate_the_runoff_state_still_supports():
    # A real runoff still fully supersedes ALL of a party's non-runoff
    # primaries the existing way (unchanged) -- this isn't the new
    # multiple-non-runoff-primaries case at all, so nothing should prune.
    db = _make_db()
    _state(db, "45", "SC")
    office = _office(db, "45")
    first_round = _primary_race(db, office, "REP", status=RaceStatus.CALLED)
    _candidate(db, first_round, "Runoff Winner", "REP")
    _candidate(db, first_round, "Runoff Loser", "REP")

    runoff = _primary_race(db, office, "REP", is_runoff=True, status=RaceStatus.CALLED)
    winner = _candidate(db, runoff, "Runoff Winner", "REP")
    loser = _candidate(db, runoff, "Runoff Loser", "REP")
    _snap(db, runoff, winner, 70, pct_reporting=0.9)
    _snap(db, runoff, loser, 30, pct_reporting=0.9)

    stats = derive_for_office(db, office, dry_run=False)

    assert stats["superseded_candidates_pruned"] == 0
    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert [c.name for c in general.candidates] == ["Runoff Winner"]


def test_derive_for_office_prunes_stale_runoff_leader_once_the_real_leader_flips():
    # Real, confirmed regression (2026-08-27): Oklahoma's real 2026
    # Governor Republican runoff had Gentner Drummond leading on an earlier
    # partial count -- added to GENERAL then, via this app's own real-
    # arithmetic clinch (estimated_outstanding_votes is a real ESTIMATE off
    # reporting percentage, not a guarantee -- an early, skewed partial
    # count can look clinched and still not hold once the rest of the real
    # vote comes in) -- but Mike Mazzei overtook him once counting
    # finished. Nothing previously re-checked source_race (the runoff
    # itself, not a superseded earlier primary) against its own later
    # self, so Drummond stayed on the GENERAL ballot alongside the real
    # current winner instead of being replaced by him.
    db = _make_db()
    _state(db, "40", "OK")
    office = _office(db, "40")
    runoff = _primary_race(db, office, "REP", is_runoff=True, status=RaceStatus.CALLED)
    early_leader = _candidate(db, runoff, "Gentner Drummond", "REP")
    real_winner = _candidate(db, runoff, "Mike Mazzei", "REP")

    # First run: an early, still-partial count has Drummond decisively
    # ahead of Mazzei's own early, still-trailing count -- genuinely
    # clinched against the (relatively small) estimated outstanding vote
    # at that point.
    _snap(db, runoff, early_leader, 100000, pct_reporting=0.6)
    _snap(db, runoff, real_winner, 1000, pct_reporting=0.6)
    derive_for_office(db, office, dry_run=False)
    general = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL).first()
    assert [c.name for c in general.candidates] == ["Gentner Drummond"]

    # Second run: counting finished -- the real, complete count has Mazzei
    # ahead instead (the still-outstanding vote at the first count broke
    # heavily his way).
    _snap(db, runoff, early_leader, 184631, pct_reporting=1.0)
    _snap(db, runoff, real_winner, 186678, pct_reporting=1.0)
    stats2 = derive_for_office(db, office, dry_run=False)

    assert stats2["superseded_candidates_pruned"] == 1
    db.refresh(general)
    assert [c.name for c in general.candidates] == ["Mike Mazzei"]
