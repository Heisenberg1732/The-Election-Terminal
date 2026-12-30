"""The flip rule for elections after 2026 (general elections and their runoffs): election_night_summary.parties_going_in."""
from datetime import date, datetime, time, timedelta, timezone

from app.models.election import Candidate, ElectionType, OfficeType, PollClose, Race, RaceStatus, ResultSnapshot, State
from app.services import election_night_summary as ens
from tests.test_race_calling_service import _make_db

NOW = datetime(2026, 12, 13, 4, 0)


def _office(db, office_type=OfficeType.HOUSE, senate_class=None):
    from app.models.election import Office

    if db.get(State, "22") is None:
        db.add(State(fips="22", abbr="LA", name="Louisiana", timezone_ids="America/Chicago"))
    office = Office(type=office_type, state_fips="22", district="06" if office_type == OfficeType.HOUSE else None, senate_class=senate_class)
    db.add(office)
    db.flush()
    return office


def _race(db, office, day, winner=None, runoff=False, incumbent=None):
    """A general with a DEM and a REP candidate; `winner` names the party that won it."""
    race = Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=day, is_runoff=runoff,
                status=RaceStatus.CALLED if winner else RaceStatus.UPCOMING)
    db.add(race)
    db.flush()
    for party in ("DEM", "REP"):
        candidate = Candidate(race_id=race.id, name=f"{party} {race.id}", party=party, incumbent=incumbent == party)
        db.add(candidate)
        db.flush()
        if winner:
            db.add(ResultSnapshot(race_id=race.id, candidate_id=candidate.id, votes=600 if party == winner else 400, pct_reporting=1.0,
                                  is_final=True, winner=party == winner, timestamp=NOW - timedelta(hours=1), source_provider="test"))
    db.commit()
    return race


def _going_in(db, race):
    year, race_id = race.election_date.year, race.id
    db.expunge_all()
    db.info["election_year"] = year                                    # the scoping a real request has: earlier years are hidden from ordinary queries
    race = db.query(Race).filter(Race.id == race_id).one()
    return ens.parties_going_in(db, [race]).get(race_id)


def test_house_seat_is_compared_with_the_runoff_that_last_filled_it():
    db = _make_db()
    try:
        office = _office(db)
        _race(db, office, date(2026, 11, 3))
        _race(db, office, date(2026, 12, 12), winner="REP", runoff=True)
        later = _race(db, office, date(2028, 11, 7), winner="DEM")
        later_id = later.id
        assert _going_in(db, later) == "REP"
        closes = [PollClose(state_fips="22", election_date=date(2028, 11, 7), local_close_time=time(20, 0), timezone="America/Chicago")]
        summary = ens.summaries_for(db, [db.get(Race, later_id)], lambda r: closes, (NOW + timedelta(days=800)).replace(tzinfo=timezone.utc))[later_id]
        assert summary.flipped and summary.previous_party == "REP"
    finally:
        db.close()


def test_a_senate_seat_is_never_compared_with_the_states_other_seat():
    db = _make_db()
    try:
        office = _office(db, OfficeType.SENATE, "II")
        office.previous_party = "REP"                                   # the 2026 seat's holder, which the other seat must not inherit
        _race(db, office, date(2026, 11, 3), winner="REP")
        assert _going_in(db, _race(db, office, date(2028, 11, 7))) is None
    finally:
        db.close()


def test_the_same_senate_seat_six_years_on_and_after_a_special():
    db = _make_db()
    try:
        office = _office(db, OfficeType.SENATE, "II")
        _race(db, office, date(2026, 11, 3), winner="DEM")
        assert _going_in(db, _race(db, office, date(2032, 11, 2))) == "DEM"
    finally:
        db.close()


def test_a_runoff_does_not_take_its_baseline_from_its_own_first_round():
    db = _make_db()
    try:
        office = _office(db, OfficeType.GOVERNOR)
        _race(db, office, date(2027, 10, 9))
        assert _going_in(db, _race(db, office, date(2027, 11, 20), runoff=True)) is None
    finally:
        db.close()


def test_the_sitting_member_marked_on_this_years_ballot_is_used_when_no_earlier_race_is_held():
    db = _make_db()
    try:
        office = _office(db, OfficeType.ATTORNEY_GENERAL)
        _race(db, office, date(2027, 10, 9), incumbent="REP")
        assert _going_in(db, _race(db, office, date(2027, 11, 20), runoff=True)) == "REP"
    finally:
        db.close()


def test_the_2026_special_marked_on_the_office_passes_its_holder_to_2028():
    db = _make_db()
    try:
        office = _office(db, OfficeType.SENATE, "III")
        office.is_special_election = True
        _race(db, office, date(2026, 11, 3), winner="REP")
        assert _going_in(db, _race(db, office, date(2028, 11, 7))) == "REP"
    finally:
        db.close()
