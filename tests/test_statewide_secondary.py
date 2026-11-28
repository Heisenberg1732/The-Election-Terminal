import copy
from datetime import datetime,timezone,date,timedelta
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models.election import State,Office,OfficeType,Race,ElectionType,RaceStatus,Candidate,ResultSnapshot
from app.services import statewide_secondary as secondary
from app.services.results_provider import RaceResultRecord


def sample():
    binding=dict(vendor='nbc',state='TN',fips='47',source_id='2026-11-03~TN~I1',source_name='2 - Prohibit state property tax',
        choices={'2':dict(candidate_id=101,db_name='Yes',source_name='Yes',source_party='yes'),
                 '3':dict(candidate_id=102,db_name='No',source_name='No',source_party='no')},units={'47001':'47001'})
    candidates=[dict(code=2,name='Yes',party='yes',votes=60,isWinner=True),dict(code=3,name='No',party='no',votes=40)]
    row=dict(raceId=binding['source_id'],officeName=binding['source_name'],electionTypeCode='G',percentIn=100,votes=100,candidates=candidates)
    data=dict(electionSeason='2026',electionType='general',stateAbbr='TN',enableLivePreview=False,currentTime='2026-11-03T20:00:00Z',
        races=[dict(electionDate='2026-11-03',summary=row,mapData={'47001':dict(candidates=copy.deepcopy(candidates),percentIn=50)})])
    return data,binding


@pytest.mark.parametrize('key,value',[('electionSeason','2024'),('electionType','primary'),('stateAbbr','TX'),('enableLivePreview',True)])
def test_secondary_rejects_wrong_namespace_or_environment(key,value):
    data,b=sample();data[key]=value
    with pytest.raises(ValueError):secondary.parse(data,b)


def test_all_choices_and_totals_are_required_and_editorial_calls_not_finality():
    data,b=sample();rows=secondary.parse(data,b)
    assert sum(r.votes for r in rows if r.county_fips is None)==100
    assert sum(r.votes for r in rows if r.county_fips=='47001')==100
    assert all(not r.is_final and r.reporting_basis=='source_progress' for r in rows)
    data['races'][0]['summary']['candidates'].pop()
    with pytest.raises(ValueError,match='roster'):secondary.parse(data,b)
    data,b=sample();data['races'][0]['summary']['votes']=120
    with pytest.raises(ValueError,match='reconcile'):secondary.parse(data,b)


def test_empty_feed_does_not_publish_fake_counted_batch():
    data,b=sample()
    for c in data['races'][0]['summary']['candidates']:c['votes']=0
    data['races'][0]['summary']['votes']=0
    assert secondary.parse(data,b) is None


def test_npr_measure_test_environment_is_never_accepted():
    _,b=sample();b.update(vendor='npr',source_id='85025',source_name='Tennessee Amendment 2')
    b['choices']['2']['source_party']='Yes';b['choices']['3']['source_party']='No'
    row=dict(id='85025',state='TN',office='I',level='state',type='General',test=False,description=b['source_name'],
        updated=1793738277556,eevp=0.1,candidates=[dict(id='2',last='Yes',party='Yes',votes=60),dict(id='3',last='No',party='No',votes=40)])
    assert len(secondary.parse({'results':[row]},b))==2
    row['test']=True
    with pytest.raises(ValueError):secondary.parse({'results':[row]},b)


def test_fox_reads_json_references_without_executing_scripts():
    values=[['ShallowReactive',1],{'path':2,'data':3,'pinia':5},'/elections/2026/midterm-results/state/tennessee',
        {'midterm-2026-ballotMeasureState-example':4},True,{'elections':6},{'ballotMeasures':7},[]]
    html='<script>alert("not executed")</script><script id="__NUXT_DATA__" type="application/json">'+json.dumps(values)+'</script>'
    data=secondary.decode_fox(html)
    assert data['namespace']=='2026-midterm' and data['ballotMeasures']==[]
    with pytest.raises(ValueError):secondary.decode_fox(html.replace('midterm-2026','midterm-2024'))


def test_fox_state_and_measure_identity_are_pinned():
    _,b=sample();b.update(vendor='fox',source_id='1 - Change allowances for denial of bail',page_path='/elections/2026/midterm-results/state/tennessee')
    b['choices']['2']['source_party']='Yes';b['choices']['3']['source_party']='No'
    row=dict(raceName=b['source_id'],stateCode='TN',stateFips='47',expectedPercentage=100,
        results=[dict(candidate=dict(npid=2,lastName='Yes'),partyCode='Yes',votes=dict(count=60)),
                 dict(candidate=dict(npid=3,lastName='No'),partyCode='No',votes=dict(count=40))])
    data=dict(namespace='2026-midterm',path=b['page_path'],ballotMeasures=[row])
    assert sum(r.votes for r in secondary.parse(data,b))==100
    row['stateCode']='IA'
    with pytest.raises(ValueError):secondary.parse(data,b)


@pytest.mark.asyncio
async def test_joint_ticket_copies_complete_actual_tally_and_keeps_target_identity(monkeypatch,tmp_path):
    path=tmp_path/'secondary.json'
    path.write_text(json.dumps(dict(election_date='2026-11-03',races={},joint_tickets={'2':dict(source_race_id=1,fips='55',choices={
        '11':dict(candidate_id=21,db_name='Running Mate A'),'12':dict(candidate_id=22,db_name='Running Mate B')})})))
    monkeypatch.setattr(secondary,'CONFIG',path)
    engine=create_engine('sqlite:///:memory:');Base.metadata.create_all(engine);factory=sessionmaker(bind=engine)
    with factory() as db:
        db.add(State(fips='55',abbr='WI',name='Wisconsin',timezone_ids='America/Chicago'))
        db.add(Office(id=1,state_fips='55',type=OfficeType.GOVERNOR));db.flush()
        db.add(Race(id=1,office_id=1,election_type=ElectionType.GENERAL,election_date=date(2026,11,3),status=RaceStatus.LIVE));db.flush()
        db.add_all([Candidate(id=11,race_id=1,name='A',party='DEM'),Candidate(id=12,race_id=1,name='B',party='REP')]);db.commit()
    now=datetime.now(timezone.utc)
    class Source:
        async def fetch_results(self,race):
            return [RaceResultRecord('A',None,60,.6,.5,False,now,candidate_id=11),RaceResultRecord('B',None,40,.4,.5,False,now,candidate_id=12)]
    provider=secondary.JointTicketResultsProvider(factory,Source())
    race=SimpleNamespace(id=2,election_type=ElectionType.GENERAL,election_date=date(2026,11,3),office=SimpleNamespace(state_fips='55'))
    rows=await provider.fetch_results(race)
    assert [(r.candidate_id,r.votes) for r in rows]==[(21,60),(22,40)]
    assert secondary.permits_batch(race,rows)
    engine.dispose()


def test_fallback_switch_does_not_mix_rosters_or_outrank_fresh_counts_with_estimated_progress():
    from app.services.race_calling_service import statewide_latest_snapshots
    engine=create_engine('sqlite:///:memory:');Base.metadata.create_all(engine);factory=sessionmaker(bind=engine)
    now=datetime.now(timezone.utc)
    with factory() as db:
        db.add(State(fips='55',abbr='WI',name='Wisconsin',timezone_ids='America/Chicago'))
        db.add(Office(id=1,state_fips='55',type=OfficeType.GOVERNOR));db.flush()
        db.add(Race(id=1,office_id=1,election_type=ElectionType.GENERAL,election_date=date(2026,11,3),status=RaceStatus.LIVE));db.flush()
        db.add_all([Candidate(id=i,race_id=1,name=str(i),party='IND') for i in [11,12,13]]);db.flush()
        for cid,votes,minute,provider,progress in [(11,100,0,'A',1),(12,80,0,'A',1),(11,110,1,'B',.5),(12,90,1,'B',.5),(13,2,1,'B',.5),(11,120,2,'A',.5)]:
            db.add(ResultSnapshot(race_id=1,candidate_id=cid,votes=votes,vote_pct=.5,pct_reporting=progress,is_final=False,
                timestamp=now+timedelta(minutes=minute),source_provider=provider,reporting_basis='source_progress'))
        db.commit()
        assert {r.candidate_id:r.votes for r in statewide_latest_snapshots(db,1)}=={11:120,12:80}
    engine.dispose()
