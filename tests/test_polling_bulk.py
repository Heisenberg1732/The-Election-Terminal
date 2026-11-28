"""Directory batching preserves the individual race's complete polling output."""
from datetime import date, timedelta
from sqlalchemy import event
from sqlalchemy.orm import joinedload
from app.models.election import Candidate, ElectionType, Poll, PollResponse, Race
from app.services.polling_service import average_polling, average_polling_many
from tests.test_polling_service import _make_db, _make_race


def test_bulk_matches_individual_averages_windows_rcv_and_withdrawals():
    db = _make_db()
    try:
        first, dem, rep = _make_race(db)
        second = Race(office_id=first.office_id, election_type=ElectionType.PRIMARY, election_date=date(2026, 6, 1))
        empty = Race(office_id=first.office_id, election_type=ElectionType.GENERAL, election_date=date(2028, 11, 7))
        db.add_all([second, empty]); db.flush()
        a = Candidate(race_id=second.id, name='Alpha', party='DEM')
        b = Candidate(race_id=second.id, name='Beta', party='DEM')
        db.add_all([a, b]); db.flush()
        today = date.today()
        for race, candidates, days, stage in [(first, (dem, rep), 3, None), (first, (dem, rep), 60, None),
                                             (second, (a, b), 1, None), (second, (a, b), 2, 'FINAL_ROUND')]:
            poll = Poll(race_id=race.id, pollster='Audit pollster', field_end_date=today-timedelta(days=days),
                        source_url='https://example.test/audit', sample_size=1000, rcv_stage=stage)
            db.add(poll); db.flush()
            db.add_all([PollResponse(poll_id=poll.id, candidate_id=candidates[0].id, pct=.51),
                        PollResponse(poll_id=poll.id, candidate_id=candidates[1].id, pct=.49)])
        db.commit()
        races = db.query(Race).options(joinedload(Race.office), joinedload(Race.candidates)).all()
        for window in (None, 14):
            expected = {r.id: average_polling(db, r, as_of=today, window_days=window) for r in races}
            assert average_polling_many(db, races, as_of=today, window_days=window) == expected
        rep.withdrawn = True; db.flush()
        assert average_polling_many(db, races)[first.id] is None
    finally:
        db.close()


def test_directory_uses_shared_record_queries():
    db = _make_db()
    try:
        first, _, _ = _make_race(db)
        races = [first]
        for _ in range(10):
            race = Race(office_id=first.office_id, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3))
            db.add(race); races.append(race)
        db.commit()
        races = db.query(Race).options(joinedload(Race.office), joinedload(Race.candidates)).all()
        statements = []
        def capture(conn, cursor, statement, params, context, many):
            statements.append(statement)
        event.listen(db.get_bind(), 'before_cursor_execute', capture)
        try:
            assert average_polling_many(db, races) == {r.id: None for r in races}
        finally:
            event.remove(db.get_bind(), 'before_cursor_execute', capture)
        assert len(statements) == 3
    finally:
        db.close()
