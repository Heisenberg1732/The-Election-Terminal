"""Election-night display stage 1 (ELECTION_NIGHT_DISPLAY_AUDIT.md): one authoritative summary of a contest and honest seat accounting. Synthetic fixtures only, in an in-memory database."""
from datetime import date, datetime, time, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models.election import Candidate, ElectionType, Office, OfficeType, PollClose, Race, RaceStatus, ResultSnapshot, State
from app.services import election_night_summary as ens
from app.services.chamber_call_counts import chamber_call_counts

DAY = date(2026, 11, 3)
AFTER = datetime(2026, 11, 4, 12, tzinfo=timezone.utc)
BEFORE = datetime(2026, 11, 3, 12, tzinfo=timezone.utc)
T0 = datetime(2026, 11, 4, 1, tzinfo=timezone.utc)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    for fips, abbr in (("42", "PA"), ("39", "OH"), ("11", "DC")):
        session.add(State(fips=fips, abbr=abbr, name=abbr, timezone_ids="America/New_York"))
        session.add(PollClose(state_fips=fips, election_date=DAY, local_close_time=time(20, 0), timezone="America/New_York"))
    session.flush()
    yield session
    session.close()
    engine.dispose()


def contest(db, kind=OfficeType.SENATE, state="42", district=None, status=RaceStatus.LIVE, parties=("DEM", "REP"), runoff=False, office=None):
    office = office or Office(state_fips=state, type=kind, district=district)
    if office.id is None:
        db.add(office)
        db.flush()
    race = Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=DAY, status=status, is_runoff=runoff)
    db.add(race)
    db.flush()
    cands = [Candidate(race_id=race.id, name=f"{p} {race.id}", party=p) for p in parties]
    db.add_all(cands)
    db.flush()
    db.refresh(race)
    return race, cands


def snap(db, race, cand, votes, when=T0, winner=False):
    db.add(ResultSnapshot(race_id=race.id, county_fips=None, candidate_id=cand.id, votes=votes, vote_pct=None, pct_reporting=50.0, timestamp=when, is_final=False, winner=winner))
    db.flush()


def summary(db, race, now=AFTER):
    return ens.summaries_for(db, [race], lambda r: db.query(PollClose).filter_by(state_fips=r.office.state_fips).all(), now)[race.id]


def test_leader_of_an_uncalled_race_is_not_a_winner(db):
    race, (d, r) = contest(db)
    snap(db, race, d, 900)
    snap(db, race, r, 100)
    s = summary(db, race)
    assert (s.phase, s.leading_party, s.called_party, s.tied) == ("live", "DEM", None, False)


def test_tie_awaiting_and_upcoming_have_no_invented_leader(db):
    race, (d, r) = contest(db)
    assert summary(db, race).phase == "awaiting" and summary(db, race).leading_party is None
    snap(db, race, d, 500)
    snap(db, race, r, 500)
    tied = summary(db, race)
    assert tied.tied and tied.leading_party is None
    assert summary(db, race, BEFORE).phase == "upcoming"


def test_call_uses_winner_not_the_current_leader_and_independents_are_other(db):
    race, (d, r, i) = contest(db, status=RaceStatus.CALLED, parties=("DEM", "REP", "IND"))
    snap(db, race, d, 600)
    snap(db, race, r, 300)
    snap(db, race, i, 700, winner=True)
    s = summary(db, race)
    assert (s.phase, s.called_party, s.leading_party) == ("called", "OTHER", "OTHER")
    snap(db, race, d, 600, winner=False)
    race2, (d2, r2) = contest(db, state="39", status=RaceStatus.CALLED)
    snap(db, race2, d2, 200)
    snap(db, race2, r2, 800, winner=True)
    assert summary(db, race2).called_party == "REP"


def test_called_status_without_a_recorded_winner_stays_unresolved(db):
    race, (d, r) = contest(db, status=RaceStatus.CALLED)
    snap(db, race, d, 10)
    s = summary(db, race)
    assert s.called_party is None and s.phase == "live"
    race2, _ = contest(db, state="39", status=RaceStatus.CALLED)          # called with no votes at all (an uncontested race)
    assert summary(db, race2).called_party is None


def test_latest_corrected_winner_is_the_one_used_and_a_withdrawn_call_is_withdrawn(db):
    race, (d, r) = contest(db, status=RaceStatus.CALLED)
    snap(db, race, d, 500, when=T0, winner=True)
    snap(db, race, r, 400, when=T0)
    snap(db, race, r, 520, when=T0 + timedelta(hours=1), winner=True)       # the correction
    assert summary(db, race).called_party == "REP"
    snap(db, race, d, 500, when=T0 + timedelta(hours=2), winner=False)       # the older winner's own latest row no longer carries the flag
    assert ens.accepted_winner(ens.latest_statewide_by_race(db, [race.id])[race.id]) == r.id
    snap(db, race, r, 520, when=T0 + timedelta(hours=3), winner=False)       # the call is withdrawn: nobody is the accepted winner any more
    assert summary(db, race).called_party is None


def test_seat_accounting_counts_each_seat_once_and_excludes_the_dc_delegate(db):
    a, (ad, ar) = contest(db, OfficeType.HOUSE, "42", "1", RaceStatus.CALLED)
    snap(db, a, ad, 9, winner=True)
    snap(db, a, ar, 1)
    runoff_office = db.get(Office, a.office_id)
    runoff, (rd, rr) = contest(db, OfficeType.HOUSE, "42", "1", RaceStatus.CALLED, runoff=True, office=runoff_office)
    snap(db, runoff, rr, 9, winner=True)                                      # the runoff supersedes its first round: ONE seat, to the runoff's winner
    snap(db, runoff, rd, 1)
    b, (bd, br) = contest(db, OfficeType.HOUSE, "42", "2", RaceStatus.CALLED)
    snap(db, b, bd, 5, winner=True)
    c, _ = contest(db, OfficeType.HOUSE, "39", "1", RaceStatus.LIVE)
    delegate, (dd, _dr) = contest(db, OfficeType.HOUSE, "11", "98", RaceStatus.CALLED)
    snap(db, delegate, dd, 9, winner=True)
    counts = chamber_call_counts(db, OfficeType.HOUSE)
    assert (counts.total_races, counts.called_dem, counts.called_rep, counts.called_other, counts.uncalled) == (3, 1, 1, 0, 1)


def test_senate_seats_reconcile_and_governor_calls_never_add_a_seat(db):
    s1, (d1, r1) = contest(db, OfficeType.SENATE, "42", None, RaceStatus.CALLED)
    snap(db, s1, d1, 5, winner=True)
    s2, (d2, r2) = contest(db, OfficeType.SENATE, "39", None, RaceStatus.LIVE)
    g, (gd, gr) = contest(db, OfficeType.GOVERNOR, "39", None, RaceStatus.CALLED)
    snap(db, g, gr, 5, winner=True)
    counts = chamber_call_counts(db, OfficeType.SENATE)
    assert counts.total_races == 2 and counts.called_dem == 1 and counts.called_rep == 0 and counts.uncalled == 1
    assert counts.called_dem + counts.called_rep + counts.called_other + counts.uncalled == counts.total_races


def test_two_contests_in_one_place_combine_only_when_they_agree(db):
    one, (d1, r1) = contest(db)
    snap(db, one, d1, 9)
    snap(db, one, r1, 1)
    special_office = Office(state_fips="42", type=OfficeType.SENATE, district=None, is_special_election=True)
    two, (d2, r2) = contest(db, office=special_office)
    snap(db, two, d2, 1)
    snap(db, two, r2, 9)
    both = ens.summaries_for(db, [one, two], lambda r: db.query(PollClose).filter_by(state_fips="42").all(), AFTER)
    mixed = ens.combine([both[one.id], both[two.id]])
    assert mixed["phase"] == "mixed" and mixed["leading_party"] is None and len(mixed["races"]) == 2
    snap(db, two, d2, 99, when=T0 + timedelta(hours=1))
    snap(db, two, r2, 9, when=T0 + timedelta(hours=1))
    both = ens.summaries_for(db, [one, two], lambda r: db.query(PollClose).filter_by(state_fips="42").all(), AFTER)
    agreed = ens.combine([both[one.id], both[two.id]])
    assert agreed["phase"] == "live" and agreed["leading_party"] == "DEM"


def test_revision_changes_only_when_accepted_results_change(db):
    race, (d, r) = contest(db)
    snap(db, race, d, 5)
    first = summary(db, race).revision
    assert summary(db, race).revision == first
    snap(db, race, d, 6, when=T0 + timedelta(minutes=5))
    assert summary(db, race).revision != first
