"""Pass/fail is a legal threshold, not a two-candidate plurality contest."""
from datetime import date,datetime,timezone
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models.election import Candidate,Office,OfficeType,Race,RaceStatus,CallBasis
from app.services import ballot_measure_calls as ballot,live_updater,statewide_secondary
from app.services.results_provider import RaceResultRecord,REPORTING_BASIS_SOURCE_PROGRESS


def test_dc_official_wards_and_winner_are_not_certification(race):
    from app.services.dc_ballot_results import parse
    info=dict(ElectionDate='2026-11-03T00:00:00',ElectionCode='G',ElectionName='General Election',
        LastUpdated='2026-11-10T20:15:24Z',PrecinctsCounted=144,TotalPrecincts=144,
        ElectionResultsTypeName='Election Night Unofficial Results')
    items=[dict(CandidateNumber=1,Contestant='Yes, to approve',PartyCode='NPN',Votes=73,TotalVotes=100,IsWinner=True),
           dict(CandidateNumber=2,Contestant='No, to reject',PartyCode='NPN',Votes=27,TotalVotes=100,IsWinner=False),
           dict(CandidateNumber=3,Contestant='OVER VOTES',PartyCode='NPN',Votes=1)]
    row=dict(OfficeName='INITIATIVE MEASURE NO. 86',ContestNumber=364,IsRCV=False,ElectionData=items)
    result=parse(info,[row],{'1':[{**row,'WardNumber':1}]},race)
    assert len(result)==4 and {r.county_fips for r in result}=={None,'11001'}
    assert [r.candidate_id for r in result if r.network_call]==[1]
    assert not any(r.is_final for r in result)
    with pytest.raises(ValueError,match='ward identity'):
        parse(info,[row],{'1':[{**row,'WardNumber':2}]},race)
    with pytest.raises(ValueError,match='wrong DC election'):
        parse({**info,'ElectionDate':'2024-11-05'},[row],{},race)


@pytest.mark.asyncio
async def test_primary_localities_keep_minor_no_network_call(race):
    from app.services.live_priority import LivePriorityResultsProvider
    class Source:
        def __init__(self,records):self.records=records
        def covers_race(self,r):return True
        async def fetch_results(self,r):return self.records
    from dataclasses import replace
    primary=rows(58,42)+[replace(r,county_fips='12001') for r in rows(58,42)]
    provider=LivePriorityResultsProvider(Source(primary),Source(rows(58,42,network=2)))
    result=await provider.fetch_results(race)
    assert len(result)==4 and [r.candidate_id for r in result if r.network_call]==[2]
    assert [r.votes for r in result]==[58,42,58,42]


@pytest.mark.asyncio
async def test_secondary_checks_later_desk_without_discarding_local_batch(race,monkeypatch):
    import httpx
    from dataclasses import replace
    race.election_type='GENERAL'
    bindings=[dict(vendor=vendor,url='https://results.example/'+vendor,fips='12',office_type='BALLOT_MEASURE')
              for vendor in ('nbc','npr')]
    monkeypatch.setattr(statewide_secondary,'registry',lambda:{'races':{'1':bindings}})
    first=rows(58,42)+[replace(r,county_fips='12001') for r in rows(58,42)]
    monkeypatch.setattr(statewide_secondary,'parse',lambda data,binding,when:first if binding['vendor']=='nbc' else rows(58,42,network=2))
    requests=[]
    def handle(request):
        requests.append(request.url)
        return httpx.Response(200,json={})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        provider=statewide_secondary.StatewideSecondaryResultsProvider()
        provider._http_client=http
        result=await provider.fetch_results(race)
        assert len(result)==4 and [r.candidate_id for r in result if r.network_call]==[2]
        await provider.fetch_results(race)
        assert len(requests)==2  # shared feeds remain cached across measure polls


@pytest.fixture
def race(monkeypatch,tmp_path):
    path=tmp_path/'rules.json'
    path.write_text(json.dumps({'races':{'1':{'fips':'12','date':'2026-11-03',
        'rule':{'numerator':3,'denominator':5,'inclusive':True}}}}))
    monkeypatch.setattr(ballot,'CONFIG',path)
    return SimpleNamespace(id=1,office=SimpleNamespace(type=OfficeType.BALLOT_MEASURE,state_fips='12',seats=1),
        election_date=date(2026,11,3),status=RaceStatus.LIVE,
        candidates=[SimpleNamespace(id=1,name='Yes',party='YES'),SimpleNamespace(id=2,name='No',party='NO')])


def rows(yes,no,*,network=None,final=False,progress=.999,basis=REPORTING_BASIS_SOURCE_PROGRESS):
    return [RaceResultRecord(name,None,votes,votes/(yes+no),progress,final,datetime.now(timezone.utc),basis,
        candidate_id=cid,source_provider='test',network_call=network==cid)
        for cid,name,votes in [(1,'Yes',yes),(2,'No',no)]]


@pytest.mark.parametrize('yes,no,network,winner',[(58,42,2,2),(62,38,1,1),(65,35,2,None)])
def test_network_outcome_respects_sixty_percent_not_plurality(race,yes,no,network,winner):
    decision=ballot.decide(race,rows(yes,no,network=network))
    assert (decision.candidate_id if decision else None)==winner
    if decision:assert decision.basis==CallBasis.NETWORK_PROJECTION


def test_final_count_can_fail_with_yes_majority_and_exact_sixty_percent_passes(race):
    assert ballot.decide(race,rows(58,42,final=True)).candidate_id==2
    assert ballot.decide(race,rows(60,40,final=True)).candidate_id==1


def test_partial_estimates_and_close_source_complete_votes_are_not_math_certainty(race):
    assert ballot.decide(race,rows(61,39,progress=.90)) is None
    assert ballot.decide(race,rows(60,40,progress=1)) is None
    assert ballot.decide(race,rows(58,42,progress=1)).candidate_id==2


def test_turnout_requirement_blocks_unsourced_yes_award_but_accepts_network(race,monkeypatch):
    monkeypatch.setattr(ballot,'policy',lambda r:dict(numerator=1,denominator=2,additional_denominator_required=True))
    assert ballot.decide(race,rows(70,30,final=True)) is None
    assert ballot.decide(race,rows(70,30,network=1)).candidate_id==1
    assert ballot.decide(race,rows(40,60,progress=1)).candidate_id==2


def test_new_hampshire_and_colorado_exception_rules(race,monkeypatch):
    monkeypatch.setattr(ballot,'policy',lambda r:dict(numerator=2,denominator=3,inclusive=True))
    assert ballot.decide(race,rows(65,35,network=2)).candidate_id==2
    monkeypatch.setattr(ballot,'policy',lambda r:dict(numerator=11,denominator=20,inclusive=True))
    assert ballot.decide(race,rows(52,48,network=2)).candidate_id==2
    monkeypatch.setattr(ballot,'policy',lambda r:dict(numerator=1,denominator=2))
    assert ballot.decide(race,rows(52,48,network=1)).candidate_id==1


def test_unknown_rules_local_aggregate_duplicate_choices_and_wrong_cycle_do_not_call(race,monkeypatch):
    race.election_date=date(2027,11,2)
    assert ballot.decide(race,rows(90,10,network=1)) is None
    race.election_date=date(2026,11,3)
    assert ballot.decide(race,rows(90,10)*2) is None
    monkeypatch.setattr(ballot,'policy',lambda r:{'kind':'local_aggregate'})
    assert ballot.decide(race,rows(90,10,network=1)) is None


def test_stored_minority_no_call_survives_and_conflicting_fresh_desk_is_not_combined(race):
    race.status=RaceStatus.CALLED
    assert ballot.decide(race,rows(58,42),accepted_winner=2).candidate_id==2
    assert ballot.decide(race,rows(62,38,network=1),accepted_winner=2).candidate_id==1


def test_stored_math_call_is_not_relabelled_as_a_network_decision(race,monkeypatch):
    race.status=RaceStatus.CALLED
    race.call_basis=CallBasis.MATH_CLINCHED
    decision=ballot.decide(race,rows(58,42),accepted_winner=2)
    assert decision.basis==CallBasis.MATH_CLINCHED
    monkeypatch.setattr(ballot,'policy',lambda r:dict(numerator=3,denominator=5,inclusive=True,require_external_projection=True))
    assert ballot.decide(race,rows(58,42),accepted_winner=2) is None
    assert ballot.decide(race,rows(58,42,network=2)).candidate_id==2


def test_nonvote_metadata_is_excluded_and_shares_are_from_recorded_choice_votes():
    shown=ballot.display_candidates([dict(name='Yes',votes=60,vote_pct=.3),dict(name='No',votes=40,vote_pct=.2),
        dict(name='Blanks',votes=20,vote_pct=.1),dict(name='Estimated Blanks',votes=80,vote_pct=.4)])
    assert [c['name'] for c in shown]==['Yes','No']
    assert [c['vote_pct'] for c in shown]==[.6,.4]


def test_fox_and_npr_calls_remain_uncertified_and_carry_no_choice(race):
    binding=dict(vendor='fox',state='FL',fips='12',page_path='/results',source_id='2 - Tax exemption',source_name='2 - Tax exemption',
        choices={'2':dict(candidate_id=1,db_name='Yes',source_name='Yes',source_party='Yes'),
                 '3':dict(candidate_id=2,db_name='No',source_name='No',source_party='No')},units={})
    fox=dict(namespace='2026-midterm',path='/results',ballotMeasures=[dict(raceName='2 - Tax exemption',stateCode='FL',stateFips='12',
        expectedPercentage=99,results=[dict(candidate=dict(npid=2,lastName='Yes'),partyCode='Yes',votes=dict(count=58),isWinner=False),
                                     dict(candidate=dict(npid=3,lastName='No'),partyCode='No',votes=dict(count=42),isWinner=True)])])
    parsed=statewide_secondary.parse(fox,binding)
    assert [r.candidate_id for r in parsed if r.network_call]==[2] and not any(r.is_final for r in parsed)
    assert live_updater._decide_call_from_records(race,parsed,False,False)==(RaceStatus.CALLED,CallBasis.NETWORK_PROJECTION)
    binding.update(vendor='npr',source_id='42',source_name='Amendment 2')
    binding['choices']={k:{**v,'source_party':'NP'} for k,v in binding['choices'].items()}
    npr=dict(results=[dict(id='42',description='Amendment 2',test=False,state='FL',type='General',office='I',level='state',
        updated=datetime.now(timezone.utc).timestamp()*1000,eevp=.99,called=True,raceCallStatus='Called',
        candidates=[dict(id='2',first='',last='Yes',party='NP',votes=58),dict(id='3',first='',last='No',party='NP',votes=42,winner='X')])])
    parsed=statewide_secondary.parse(npr,binding)
    assert [r.candidate_id for r in parsed if r.network_call]==[2] and not any(r.is_final for r in parsed)


def test_writer_retains_minority_winner_and_repairs_unchanged_batch(race,monkeypatch):
    engine=create_engine('sqlite://')
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        office=Office(id=1,state_fips='12',type=OfficeType.BALLOT_MEASURE,district='Amendment 2')
        actual=Race(id=1,office=office,election_date=date(2026,11,3),status=RaceStatus.LIVE,election_type='GENERAL')
        db.add_all([actual,Candidate(id=1,race=actual,name='Yes',party='YES'),Candidate(id=2,race=actual,name='No',party='NO')])
        db.commit()
        records=rows(58,42,network=2)
        live_updater._write_matched_snapshots(db,actual,records,'test')
        actual.status,actual.call_basis=live_updater._decide_call_from_records(actual,records,False,False)
        live_updater._record_new_general_winner(db,actual)
        db.commit()
        accepted=__import__('app.services.race_calling_service',fromlist=['statewide_latest_snapshots']).statewide_latest_snapshots(db,1)
        assert [r.candidate_id for r in accepted if r.winner]==[2]
        from app.api import routes_map
        monkeypatch.setattr(routes_map,'_race_level_expected_votes_left',lambda *args:(0,1.0))
        actual.call_basis=CallBasis.MATH_CLINCHED
        payload=routes_map._round_summary(db,actual,accepted,set(),False)
        assert not any(c['winner'] for c in payload['candidates'])
        assert [c['name'] for c in payload['candidates'] if c['projected_winner']]==['No']
        actual.call_basis=CallBasis.NETWORK_PROJECTION
        for snapshot in accepted:snapshot.winner=None
        db.commit()
        live_updater._write_matched_snapshots(db,actual,records,'unchanged')
        assert live_updater._record_new_general_winner(db,actual)
        assert [r.candidate_id for r in accepted if r.winner]==[2]
