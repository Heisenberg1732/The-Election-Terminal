"""Counting history and the live call -> stored winner -> seat bar contract."""
from datetime import date, datetime, time, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, get_db
from app.models.election import Candidate, CallBasis, ElectionType, Office, OfficeType, PollClose, Race, RaceStatus, ResultSnapshot, State
from app.services import election_night_summary as ens, live_updater
from app.services.results_provider import MockResultsProvider, RaceResultRecord
from app.services.vote_history import history

T = datetime(2026, 11, 4, 1, tzinfo=timezone.utc)


@pytest.fixture
def db():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        session.add(State(fips='18', abbr='IN', name='Indiana', timezone_ids='America/New_York'))
        session.add(PollClose(state_fips='18', election_date=date(2026, 11, 3), local_close_time=time(18), timezone='America/New_York'))
        session.flush()
        yield session
    engine.dispose()


def race(db, kind=OfficeType.SENATE, rcv=False):
    o = Office(state_fips='18', type=kind, seats=1)
    db.add(o); db.flush()
    r = Race(office_id=o.id, election_date=date(2026, 11, 3), election_type=ElectionType.GENERAL, status=RaceStatus.LIVE, is_rcv=rcv)
    db.add(r); db.flush()
    db.add_all([Candidate(race_id=r.id, name='Democrat', party='DEM'), Candidate(race_id=r.id, name='Republican', party='REP')])
    db.flush(); db.refresh(r)
    return r


def snap(db, r, cid, votes, offset=0, source='one', final=False, pct=.6, basis='source_progress', unit=None, round=None):
    s = ResultSnapshot(race_id=r.id, candidate_id=r.candidates[cid].id, county_fips=unit, votes=votes, pct_reporting=pct,
        timestamp=T+timedelta(minutes=offset), source_provider=source, is_final=final, reporting_basis=basis, round_number=round)
    db.add(s); db.flush(); return s


def test_history_has_real_batches_carry_forward_corrections_and_no_inferred_zeros(db):
    r = race(db)
    snap(db,r,0,100); snap(db,r,1,90)
    snap(db,r,1,110,offset=1)  # unchanged Democratic count carries forward
    snap(db,r,0,95,offset=2)   # real downward correction
    snap(db,r,0,120,offset=3,source='two')  # new provider has no Republican row yet
    snap(db,r,0,999,offset=4,unit='18001')   # local rows are not double-counted
    data=history(db,r);d,rep=[str(c.id) for c in r.candidates]
    assert len(data['points']) == 4
    assert data['points'][1]['votes']=={d:100,rep:110}
    assert data['points'][2]['votes'][d]==95
    assert rep not in data['points'][3]['votes']
    assert data['tracking'] and data['call'] is None
    assert data['points'][0]['time']==T.isoformat()


def test_measure_history_excludes_nonvotes_from_options_and_points(db):
    r=race(db,kind=OfficeType.BALLOT_MEASURE)
    blank=Candidate(race_id=r.id,name='Blanks',party='NP')
    db.add(blank)
    db.flush()
    snap(db,r,0,60)
    snap(db,r,1,40)
    db.add(ResultSnapshot(race_id=r.id,candidate_id=blank.id,votes=300,pct_reporting=1,
        timestamp=T,source_provider='one',is_final=False,reporting_basis='source_progress'))
    db.flush()
    data=history(db,r)
    assert {s['id'] for s in data['series']}=={c.id for c in r.candidates if c.name!='Blanks'}
    assert str(blank.id) not in data['points'][0]['votes']


def test_reporting_is_not_certification_and_a_call_does_not_stop_history(db):
    r=race(db);r.status=RaceStatus.CALLED;r.called_at=T;r.call_basis=CallBasis.MATH_CLINCHED
    snap(db,r,0,600,pct=1,basis='expected_vote');snap(db,r,1,400,pct=1,basis='expected_vote')
    data=history(db,r);assert data['tracking'] and not data['certified'] and data['call']['time']==T.isoformat()
    snap(db,r,0,610,offset=1,pct=1,basis='expected_vote',final=True)
    assert not history(db,r)['certified']
    snap(db,r,1,410,offset=1,pct=1,basis='expected_vote',final=True)
    data=history(db,r);assert data['certified'] and not data['tracking'] and len(data['points'])==2


def test_local_only_history_sums_real_units_and_discloses_partial_coverage(db):
    r=race(db)
    snap(db,r,0,100,unit='18001');snap(db,r,1,80,unit='18001')
    snap(db,r,0,60,unit='18003',offset=1);snap(db,r,1,70,unit='18003',offset=1)
    data=history(db,r)
    assert data['scope']=='reporting_localities' and data['tracking'] and not data['certified']
    assert sorted(data['points'][-1]['votes'].values())==[150,160]
    snap(db,r,0,160,offset=2);snap(db,r,1,150,offset=2)
    data=history(db,r)
    assert data['scope']=='racewide' and len(data['points'])==1
    assert sorted(data['points'][-1]['votes'].values())==[150,160]  # no double counting


def test_rcv_tabulation_rounds_are_separate_not_added_as_new_ballots(db):
    r=race(db,rcv=True)
    snap(db,r,0,100,round=1);snap(db,r,1,80,round=1)
    snap(db,r,0,120,round=2,offset=1);snap(db,r,1,90,round=2,offset=1)
    data=history(db,r);assert data['round_number']==2 and len(data['points'])==1
    assert sum(data['points'][0]['votes'].values())==210
    assert sum(history(db,r,round_number=1)['points'][0]['votes'].values())==180


def test_quiet_history_downsampling_keeps_lead_changes_and_corrections(db):
    r=race(db)
    for i in range(30):
        snap(db,r,0,100+i*5,offset=i);snap(db,r,1,90+i*5,offset=i)
    snap(db,r,1,500,offset=30);snap(db,r,1,200,offset=31)
    data=history(db,r,max_points=8)
    times={p['time'] for p in data['points']}
    assert data['sampled'] and data['total_points']==32
    assert (T+timedelta(minutes=30)).isoformat() in times
    assert (T+timedelta(minutes=31)).isoformat() in times


def test_summary_uses_fresh_source_cohort_not_old_percentage_or_extra_choices(db):
    r=race(db)
    snap(db,r,0,100,pct=.9);snap(db,r,1,90,pct=.9)
    snap(db,r,0,110,offset=1,source='two',pct=.5);snap(db,r,1,130,offset=1,source='two',pct=.5)
    snapshots=ens.latest_statewide_by_race(db,[r.id])[r.id]
    assert {s.source_provider for s in snapshots}=={'two'}
    summary=ens.summarize_race(r,snapshots,RaceStatus.LIVE,{c.id:c.party for c in r.candidates})
    assert summary.leading_party=='REP'
    snap(db,r,0,140,offset=2,source='two',pct=.4)
    snapshots=ens.latest_statewide_by_race(db,[r.id])[r.id]
    assert ens.summarize_race(r,snapshots,RaceStatus.LIVE,{c.id:c.party for c in r.candidates}).leading_party=='DEM'


@pytest.mark.asyncio
async def test_live_call_records_winner_grows_seat_count_and_survives_later_batch(db):
    r=race(db);db.commit();events=[]
    async def broadcast(event):events.append(event)
    provider=MockResultsProvider({r.id:[
        RaceResultRecord('Democrat',None,900,.9,.99,False,T,reporting_basis='expected_vote'),
        RaceResultRecord('Republican',None,100,.1,.99,False,T,reporting_basis='expected_vote')]})
    await live_updater.poll_once(db,provider,broadcast,now=T)
    assert r.status==RaceStatus.CALLED
    assert ens.seat_accounting(db,OfficeType.SENATE).called_dem==1
    provider=MockResultsProvider({r.id:[
        RaceResultRecord('Democrat',None,950,.9,1,False,T+timedelta(minutes=1),reporting_basis='expected_vote'),
        RaceResultRecord('Republican',None,105,.1,1,False,T+timedelta(minutes=1),reporting_basis='expected_vote')]})
    await live_updater.poll_once(db,provider,broadcast,now=T+timedelta(minutes=1))
    assert ens.seat_accounting(db,OfficeType.SENATE).called_dem==1
    assert history(db,r)['tracking'] and len(history(db,r)['points'])==2
    assert any(e.get('type')=='race_update' for e in events)


def test_late_uncertified_race_is_still_polled_with_hourly_backoff(db):
    r=race(db);r.status=RaceStatus.CALLED;r.called_at=T-timedelta(days=60);r.election_date=(T-timedelta(days=60)).date()
    snap(db,r,0,100,pct=1);snap(db,r,1,90,pct=1)
    live_updater._late_certification_checks.pop(r.id,None)
    assert r in live_updater._called_races_needing_county_backfill(db,T)
    assert r not in live_updater._called_races_needing_county_backfill(db,T)
    live_updater._late_certification_checks.pop(r.id,None)


def test_history_endpoint_validates_state_and_never_exposes_modeled_votes(db):
    from app.api.routes_map import router
    r=race(db);modeled=race(db,kind=OfficeType.HYPOTHETICAL_MARGIN)
    snap(db,r,0,10);db.commit()
    app=FastAPI();app.include_router(router);app.dependency_overrides[get_db]=lambda:db
    client=TestClient(app)
    response=client.get(f'/api/state/18/race/{r.id}/vote-history')
    assert response.status_code==200 and response.json()['available'] and response.headers['cache-control']=='no-store'
    assert client.get(f'/api/state/21/race/{r.id}/vote-history').status_code==404
    assert client.get(f'/api/state/18/race/{r.id}/vote-history?round_number=-1').status_code==422
    assert not client.get(f'/api/state/18/race/{modeled.id}/vote-history').json()['available']


def test_the_call_line_never_lands_after_the_count_that_carried_the_winner():
    from datetime import datetime, timedelta
    from types import SimpleNamespace
    from app.services.vote_history import _call_time

    first = datetime(2026, 11, 4, 12, 52)
    rows = [SimpleNamespace(timestamp=datetime(2026, 11, 4, 9, 27), winner=None), SimpleNamespace(timestamp=first, winner=True)]
    late = SimpleNamespace(called_at=first + timedelta(hours=5))               # recorded long after the data (a restart, a late sweep)
    early = SimpleNamespace(called_at=first - timedelta(minutes=2))            # recorded just before the flagged count: kept
    none = SimpleNamespace(called_at=first + timedelta(hours=5))
    assert _call_time(late, rows) == first
    assert _call_time(early, rows) == early.called_at
    assert _call_time(none, rows[:1]) == none.called_at                        # no row carries a winner: the recorded time stands
