"""The fast lookup must return the same authoritative rows as the old ranking."""
from datetime import datetime, timedelta, date
import pytest
from sqlalchemy import create_engine, func, case, select, text
from sqlalchemy.orm import Session
from app.db import Base
from app.models.election import ResultSnapshot as S, State, Office, OfficeType, Race, ElectionType, Candidate
from app.services.race_calling_service import latest_snapshot_map, statewide_latest_snapshots


@pytest.fixture
def db():
    engine=create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(State(fips='48',name='Texas',abbr='TX',timezone_ids='America/Chicago'))
        office=Office(type=OfficeType.SENATE,state_fips='48')
        db.add(office);db.flush()
        race=Race(office_id=office.id,election_type=ElectionType.GENERAL,election_date=date(2026,11,3))
        db.add(race);db.flush()
        db.add_all([Candidate(id=1,race_id=race.id,name='One',party='DEM'),Candidate(id=2,race_id=race.id,name='Two',party='REP')]);db.flush()
        yield db,race.id
    engine.dispose()


def add(db, rid, cid=1, county=None, *, votes=10, progress=.5, final=False, minute=0, basis=None, provider=None):
    row=S(race_id=rid,candidate_id=cid,county_fips=county,votes=votes,pct_reporting=progress,
        is_final=final,timestamp=datetime(2026,11,4)+timedelta(minutes=minute),reporting_basis=basis,source_provider=provider)
    db.add(row);db.flush();return row.id


def old_ids(db,rid):
    order=(S.votes.isnot(None).desc(),S.is_final.desc(),
        case((S.reporting_basis=='source_progress',-1.0),else_=func.coalesce(S.pct_reporting,-1.0)).desc(),S.timestamp.desc())
    ranked=select(S.id,func.row_number().over(partition_by=(S.county_fips,S.candidate_id),order_by=order).label('rn')).where(S.race_id==rid).subquery()
    return set(db.scalars(select(ranked.c.id).where(ranked.c.rn==1)))


def test_matches_original_ranking_and_new_corrections_without_cache(db):
    db,rid=db
    for county in (None,'48001','48003'):
        for cid in (1,2):
            add(db,rid,cid,county,votes=100,progress=.8,minute=1)
            add(db,rid,cid,county,votes=110,progress=.6,minute=2)
            add(db,rid,cid,county,votes=200,progress=1,basis='source_progress',minute=3)
            add(db,rid,cid,county,votes=None,progress=1,final=True,minute=4)
    assert {r.id for r in latest_snapshot_map(db,rid).values()}==old_ids(db,rid)
    fixed=add(db,rid,county='48001',votes=95,progress=.8,minute=5)
    assert latest_snapshot_map(db,rid)[('48001',1)].id==fixed
    assert {r.id for r in latest_snapshot_map(db,rid).values()}==old_ids(db,rid)
    final=add(db,rid,county='48001',votes=90,progress=1,final=True,minute=6)
    add(db,rid,county='48001',votes=100,progress=1,minute=7)
    assert latest_snapshot_map(db,rid)[('48001',1)].id==final


def test_statewide_keeps_latest_general_provider_roster(db):
    db,rid=db
    add(db,rid,cid=1,provider='old',votes=100,minute=1)
    add(db,rid,cid=2,provider='old',votes=110,minute=1)
    new=add(db,rid,cid=1,provider='new',votes=95,minute=2)
    assert [r.id for r in statewide_latest_snapshots(db,rid)]==[new]


def test_reusable_query_binds_race_ids_and_still_reads_new_corrections(db):
    from app.services.snapshot_selection import authoritative_snapshots, _unfiltered_statement
    db, rid = db
    first = add(db,rid,votes=100,minute=1)
    other = Race(office_id=1,election_type=ElectionType.PRIMARY,election_date=date(2026,3,3))
    db.add(other);db.flush()
    second = add(db,other.id,votes=200,minute=1)
    _unfiltered_statement.cache_clear()
    assert [r.id for r in authoritative_snapshots(db,S,rid)] == [first]
    assert [r.id for r in authoritative_snapshots(db,S,other.id)] == [second]
    corrected = add(db,rid,votes=90,minute=2)
    assert [r.id for r in authoritative_snapshots(db,S,rid)] == [corrected]
    assert _unfiltered_statement.cache_info().misses == 1


def test_matching_index_covers_keys_and_authority_lookup(db):
    db,rid=db
    from app.services.snapshot_selection import authority_order
    query=select(S.id).where(S.race_id==rid,S.county_fips.is_(None),S.candidate_id==1).order_by(*authority_order(S)).limit(1)
    sql=str(query.compile(db.bind,compile_kwargs={'literal_binds':True}))
    plan=' '.join(str(row) for row in db.execute(text('EXPLAIN QUERY PLAN '+sql)))
    assert 'ix_result_snapshots_authority' in plan
    assert 'TEMP B-TREE' not in plan


def test_existing_database_adds_indexes_once_without_changing_returns(db,monkeypatch):
    db,rid=db
    add(db,rid,votes=73);db.commit()
    import app.db as database
    monkeypatch.setattr(database,'engine',db.bind)
    with db.bind.begin() as conn:
        conn.execute(text('DROP INDEX ix_result_snapshots_authority'))
        conn.execute(text('DROP INDEX ix_result_snapshots_statewide_provider'))
    database.init_db(max_attempts=1)
    database.init_db(max_attempts=1)
    names=set(db.execute(text("SELECT name FROM sqlite_master WHERE type='index'" )).scalars())
    assert {'ix_result_snapshots_authority','ix_result_snapshots_statewide_provider'}<=names
    assert db.query(S.votes).all()==[(73,)]
