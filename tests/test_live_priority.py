from copy import deepcopy
from datetime import date, datetime, timezone, timedelta
from types import SimpleNamespace
import asyncio

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models.election import Candidate, ElectionType, Office, OfficeType, Race, RaceStatus, State
from app.services import live_priority as fast, live_updater, statewide_secondary
from app.services.results_provider import ResultsProvider, RaceResultRecord


def sample():
    binding=dict(vendor='nbc',fips='21',state='KY',office_type='SENATE',source_id='2026-11-03~KY~S',
        source_name='U.S. Senate',choices={'a':dict(candidate_id=11,db_name='Alpha',source_name='Alpha',source_party='dem'),
        'b':dict(candidate_id=12,db_name='Beta',source_name='Beta',source_party='gop')},units={})
    payload=dict(electionSeason='2026',electionType='general',electionDate='2026-11-03',officeCode='S',enableLivePreview=False,
        currentTime=datetime.now(timezone.utc).isoformat(),mapData={'KY':dict(stateCode='KY',tooltip=dict(electionTypeCode='G',officeCode='S',
            percentIn=50,totalVote=100,candidates=[dict(name='Alpha',party='Dem',votes=60),dict(name='Beta',party='Rep',votes=40)]))})
    race=SimpleNamespace(id=1,election_type=ElectionType.GENERAL,election_date=date(2026,11,3),
        office=SimpleNamespace(state_fips='21',type=OfficeType.SENATE,district=None))
    return binding,payload,race


class Dummy(ResultsProvider):
    GENERAL_ELECTION_READY=True
    def __init__(self,rows=None,gate=None):self.rows=rows;self.calls=0;self.gate=gate;self.closed=False
    async def fetch_results(self,race):
        self.calls+=1
        if self.gate:await self.gate.wait()
        return self.rows
    async def aclose(self):self.closed=True


def test_national_parser_uses_real_tallies_and_does_not_import_editorial_calls():
    b,p,r=sample();p['mapData']['KY']['tooltip']['isWinner']=True
    rows=fast.bulk_records(p,b,datetime.now(timezone.utc))
    assert [(s.candidate_id,s.votes) for s in rows]==[(11,60),(12,40)]
    assert all(not s.is_final and s.reporting_basis=='source_progress' for s in rows)


@pytest.mark.parametrize('field,value',[('electionSeason','2024'),('electionDate','2026-05-19'),('electionType','primary'),('officeCode','H'),('enableLivePreview',True)])
def test_national_parser_rejects_wrong_event(field,value):
    b,p,r=sample();p[field]=value
    with pytest.raises(ValueError):fast.bulk_records(p,b,datetime.now(timezone.utc))


def test_national_parser_rejects_missing_choice_wrong_party_and_mismatched_total():
    b,p,r=sample()
    for mutation in ('roster','party','total','stage','state'):
        data=deepcopy(p);row=data['mapData']['KY']['tooltip']
        if mutation=='roster':row['candidates'].pop()
        if mutation=='party':row['candidates'][0]['party']='Rep'
        if mutation=='total':row['totalVote']=999
        if mutation=='stage':row['electionTypeCode']='P'
        if mutation=='state':data['mapData']['KY']['stateCode']='IN'
        with pytest.raises(ValueError):fast.bulk_records(data,b,datetime.now(timezone.utc))


@pytest.mark.asyncio
async def test_slow_primary_does_not_hold_up_fast_totals_and_one_bulk_request_serves_many_races(monkeypatch):
    b,p,r=sample();gate=asyncio.Event();primary=Dummy(gate=gate);secondary=Dummy();requests=[]
    monkeypatch.setattr(fast,'registry',lambda:{'races':{'1':[b]}})
    def respond(req):requests.append(str(req.url));return httpx.Response(200,json=p)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        provider=fast.LivePriorityResultsProvider(primary,secondary,http)
        try:
            results=await asyncio.wait_for(asyncio.gather(*(provider.fetch_results(r) for _ in range(20))),timeout=.8)
            assert all(sum(s.votes for s in rows)==100 for rows in results)
            assert len(requests)==1 and len(provider._workers)==12
            assert not gate.is_set()
            assert provider.snapshot()['enrichment_in_flight']<=1
        finally:await provider.aclose()
        assert not http.is_closed  # injected client is caller-owned


@pytest.mark.asyncio
async def test_certified_primary_wins_and_locals_keep_their_own_provenance(monkeypatch):
    b,p,r=sample();monkeypatch.setattr(fast,'registry',lambda:{'races':{'1':[b]}})
    local=RaceResultRecord('Alpha','21001',20,1,.2,False,datetime.now(timezone.utc),candidate_id=11,source_provider='civicapi:one')
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(200,json=p))) as http:
        provider=fast.LivePriorityResultsProvider(Dummy(),Dummy(),http)
        try:
            provider._enriched['1']=[local]
            rows=await provider.fetch_results(r)
            assert rows[-1] is local and sum(s.votes for s in rows if s.county_fips is None)==100
            monkeypatch.setattr(statewide_secondary,'registry',lambda:{'races':{'1':[b]}})
            assert statewide_secondary.permits_batch(r,rows)
            final=[RaceResultRecord(n,None,v,v/100,1,True,datetime.now(timezone.utc),candidate_id=i,source_provider='official')
                for n,v,i in [('Alpha',61,11),('Beta',39,12)]]
            provider._enriched['1']=final
            assert await provider.fetch_results(r) is final
        finally:await provider.aclose()


@pytest.mark.asyncio
async def test_rate_limit_is_shared_and_does_not_trigger_a_retry_for_every_race(monkeypatch):
    b,p,r=sample();calls=[]
    monkeypatch.setattr(fast,'registry',lambda:{'races':{'1':[b]}})
    def response(req):calls.append(req);return httpx.Response(429,headers={'Retry-After':'120'})
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as http:
        provider=fast.LivePriorityResultsProvider(Dummy(),Dummy(),http)
        try:
            assert all(v is None for v in await asyncio.gather(*(provider.fetch_results(r) for _ in range(20))))
            assert len(calls)==1 and provider._blocked['SENATE']>fast.time.monotonic()+110
        finally:await provider.aclose()


@pytest.mark.asyncio
async def test_verified_zero_bulk_does_not_fan_out_to_detail_pages(monkeypatch):
    b,p,r=sample();row=p['mapData']['KY']['tooltip'];row['totalVote']=0
    for c in row['candidates']:c['votes']=0
    monkeypatch.setattr(fast,'registry',lambda:{'races':{'1':[b]}})
    secondary=Dummy()
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(200,json=p))) as http:
        provider=fast.LivePriorityResultsProvider(Dummy(),secondary,http)
        try:
            assert await provider.fetch_results(r) is None
            assert secondary.calls==0 and provider.requests==1
        finally:await provider.aclose()


def test_fast_and_background_database_lanes_are_disjoint_and_cross_midnight():
    engine=create_engine('sqlite:///:memory:');Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        db.add(State(fips='21',abbr='KY',name='Kentucky',timezone_ids='America/New_York'));db.flush()
        for i,kind,etype,day in [(1,OfficeType.HOUSE,ElectionType.GENERAL,date(2026,11,3)),
            (2,OfficeType.STATE_LEG_LOWER,ElectionType.GENERAL,date(2026,11,3)),
            (3,OfficeType.HOUSE,ElectionType.PRIMARY,date(2026,5,19))]:
            o=Office(state_fips='21',type=kind);db.add(o);db.flush()
            db.add(Race(id=i,office_id=o.id,election_type=etype,election_date=day,status=RaceStatus.LIVE))
        db.flush();now=datetime(2026,11,4,2,tzinfo=timezone.utc)
        db.info['poll_lane']='fast';a={r.id for r in db.query(Race).filter(live_updater._polling_lane_scope(db,now))}
        db.info['poll_lane']='background';b={r.id for r in db.query(Race).filter(live_updater._polling_lane_scope(db,now))}
        db.info['poll_lane']='legislative';c={r.id for r in db.query(Race).filter(live_updater._polling_lane_scope(db,now))}
        assert a=={1} and b=={3} and c=={2} and not (a&b or a&c or b&c)
    engine.dispose()


@pytest.mark.asyncio
async def test_slow_background_cycle_does_not_delay_next_fast_cycle(monkeypatch):
    calls=[];gate=asyncio.Event()
    async def cycle(factory,provider,broadcast,now=None,*,lane=None):
        calls.append(lane)
        if lane=='background':await gate.wait()
        return timedelta(seconds=.01)
    monkeypatch.setattr(live_updater,'poll_cycle',cycle)
    provider=SimpleNamespace(supports_fast_lane=True)
    task=asyncio.create_task(live_updater.run_forever(None,provider,None))
    try:
        for _ in range(100):
            if calls.count('fast')>=2:break
            await asyncio.sleep(.01)
        assert calls.count('fast')>=2 and 'background' in calls and not gate.is_set()
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task


def test_enrichment_copy_remains_readable_after_writer_commit_and_session_close():
    engine=create_engine('sqlite:///:memory:');Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        db.add(State(fips='21',abbr='KY',name='Kentucky',timezone_ids='America/New_York'))
        o=Office(state_fips='21',type=OfficeType.SENATE);db.add(o);db.flush()
        r=Race(office_id=o.id,election_type=ElectionType.GENERAL,election_date=date(2026,11,3),status=RaceStatus.LIVE)
        db.add(r);db.flush();db.add(Candidate(race_id=r.id,name='Alpha',party='DEM'));db.flush()
        clone=fast.detached_race(r);db.commit()
    assert clone.office.state.abbr=='KY' and clone.candidates[0].name=='Alpha'
    assert clone.candidates[0].race is clone and not hasattr(clone,'_sa_instance_state')
    engine.dispose()


@pytest.mark.asyncio
async def test_conditional_requests_preserve_the_original_observation_on_304(monkeypatch):
    b,p,r=sample();requests=[]
    monkeypatch.setattr(fast,'registry',lambda:{'races':{'1':[b]}})
    def response(req):
        requests.append(req)
        if len(requests)==1:return httpx.Response(200,json=p,headers={'ETag':'"batch-one"'})
        assert req.headers['if-none-match']=='"batch-one"'
        return httpx.Response(304)
    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as http:
        provider=fast.LivePriorityResultsProvider(Dummy(),Dummy(),http)
        try:
            a=await provider.fetch_results(r);clock,data,when=provider._bulk['SENATE'];provider._bulk['SENATE']=(clock-10,data,when)
            b=await provider.fetch_results(r)
            assert a[0].timestamp==b[0].timestamp and a[0].votes==b[0].votes and len(requests)==2
        finally:await provider.aclose()


def _nm_rows(provider, votes, reporting):
    now = datetime.now(timezone.utc)
    return [RaceResultRecord('Alpha', None, votes[0], votes[0] / sum(votes), reporting, False, now, candidate_id=11, source_provider=provider),
            RaceResultRecord('Beta', None, votes[1], votes[1] / sum(votes), reporting, False, now, candidate_id=12, source_provider=provider),
            RaceResultRecord('Alpha', '21001', 5, .5, reporting, False, now, candidate_id=11, source_provider=provider)]


@pytest.mark.asyncio
async def test_new_mexicos_official_rows_win_over_a_secondary_with_the_same_votes_and_lower_progress(monkeypatch):
    b, p, r = sample()
    monkeypatch.setattr(fast, 'registry', lambda: {'races': {'1': [dict(b, vendor='fox')]}})
    fox = _nm_rows('fox_general:4 - Amendment', (60, 40), .9846)
    official = _nm_rows('nm_sos:1378', (60, 40), 1.0)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=p))) as http:
        provider = fast.LivePriorityResultsProvider(Dummy(), Dummy(rows=fox), http)
        try:
            provider._enriched['1'] = official
            assert await provider.fetch_results(r) is official
            provider._enriched['1'] = _nm_rows('nm_sos:1378', (50, 40), 1.0)          # a secondary with MORE counted votes is still the fresher one
            assert await provider.fetch_results(r) is not provider._enriched['1']
        finally:
            await provider.aclose()
