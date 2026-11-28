from types import SimpleNamespace as N

from app.services.reviewed_candidate_aliases import deduplicate_snapshots


def row(cid, name, *, race=186, county="35045", votes=100):
    return N(candidate_id=cid, candidate=N(name=name), race_id=race,
             county_fips=county, votes=votes)


def test_hull_alias_is_not_an_additional_candidate_or_vote_total():
    legacy = row(19433, "Gregg Hull", votes=23568)
    current = row(2409, "Greggory Hull", votes=23586)
    dem = row(702, "Deb Haaland", votes=15071)
    assert deduplicate_snapshots([legacy, current, dem]) == [current, dem]
    assert sum(r.votes for r in deduplicate_snapshots([legacy, current, dem])) == 38657


def test_preserves_legacy_only_counties_and_does_not_replace_with_null_votes():
    legacy = row(19433, "Gregg Hull")
    other_county = row(2409, "Greggory Hull", county="35001")
    missing = row(2409, "Greggory Hull", votes=None)
    assert deduplicate_snapshots([legacy, other_county, missing]) == [legacy, other_county, missing]


def test_exact_identity_and_race_guards():
    legacy = row(19433, "Different person")
    current = row(2409, "Greggory Hull")
    assert deduplicate_snapshots([legacy, current]) == [legacy, current]
    legacy = row(19433, "Gregg Hull", race=900)
    assert deduplicate_snapshots([legacy, current]) == [legacy, current]


def test_primary_alias_and_statewide_results_use_the_same_rule():
    legacy = row(336, "Gregg Hull", race=115, county=None)
    current = row(582, "Greggory Hull", race=115, county=None)
    assert deduplicate_snapshots([legacy, current]) == [current]


def test_sql_selection_and_in_memory_selection_agree_for_county_returns():
    from datetime import date, datetime
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.db import Base
    from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, ResultSnapshot, State
    from app.services.race_calling_service import best_snapshot_per_candidate, latest_snapshot_map

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            db.add(State(fips="35", abbr="NM", name="New Mexico", timezone_ids="America/Denver"))
            db.add(Office(id=1, state_fips="35", type=OfficeType.GOVERNOR))
            db.flush()
            db.add(Race(id=186, office_id=1, election_type=ElectionType.GENERAL, election_date=date(2026, 11, 3)))
            db.flush()
            db.add_all([Candidate(id=19433, race_id=186, name="Gregg Hull", party="REP"),
                        Candidate(id=2409, race_id=186, name="Greggory Hull", party="Republican")])
            db.flush()
            rows = [ResultSnapshot(race_id=186, candidate_id=cid, county_fips="35045", votes=votes,
                                   vote_pct=pct, pct_reporting=1, is_final=False, timestamp=datetime(2026, 11, day))
                    for cid, votes, pct, day in [(19433, 23568, .6107, 5), (2409, 23586, .610135, 25)]]
            db.add_all(rows)
            db.flush()
            assert list(best_snapshot_per_candidate(rows)) == [2409]
            assert list(latest_snapshot_map(db, 186)) == [("35045", 2409)]
            # Display deduplication does not erase either source's history.
            assert db.query(ResultSnapshot).count() == 2
    finally:
        engine.dispose()
