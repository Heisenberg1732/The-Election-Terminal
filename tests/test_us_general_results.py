"""Offline tests: source identity, cumulative totals, locality levels and scheduling."""
import asyncio
import copy
from datetime import date, datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models.election import State,Office,OfficeType,Race,ElectionType,RaceStatus,Candidate,ResultSnapshot
from app.services import us_general_results as general, enhanced_voting_client as ev, live_updater, race_calling_service
from app.services.results_provider import RaceResultRecord,CompositeResultsProvider,ResultsProvider


def sample():
    binding=dict(source_id=1,state='TX',fips='48',office_type='SENATE',district=None,source_type='US Senate',
        source_scope='General',source_name='Texas US Senate',test_data=False,
        choices={'11':dict(candidate_id=101,db_name='Alice',source_name='Alice',source_party='Democratic'),
                 '12':dict(candidate_id=102,db_name='Bob',source_name='Bob',source_party='Republican')},units={})
    candidates=[dict(candidate_id=11,name='Alice',party='Democratic',votes=60,percent=60,winner=True),
                dict(candidate_id=12,name='Bob',party='Republican',votes=40,percent=40,winner=False)]
    payload=dict(country='US',province='TX',election_date='2026-11-03T05:00:00Z',election_type='US Senate',
        election_scope='General',election_name='Texas US Senate',test_data=False,percent_reporting=100,
        candidates=candidates,region_results={})
    return payload,binding


@pytest.mark.asyncio
async def test_legislative_cached_detail_never_waits_for_state_search(tmp_path):
    payload,b=sample();b.update(office_type='STATE_LEG_LOWER',district='001')
    payload.update(election_type='State House')
    b['source_type']='State House'
    path=tmp_path/'registry.json'
    path.write_text(json.dumps(dict(schema_version=1,election_date=general.DATE,races={'1':b},geographies={})))
    provider=general.CivicGeneralResultsProvider(config_path=path)
    provider.start_background_tasks=lambda:None
    rows=general.records_from_payload(payload,b)
    provider._local['1']=(general.time.monotonic(),rows);provider._attested['1']=general.time.monotonic()
    async def forbidden(*args):raise AssertionError('legislative detail must not call state search')
    provider._state_rows=forbidden
    race=SimpleNamespace(id=1,election_type=ElectionType.GENERAL,election_date=date(2026,11,3),
        office=SimpleNamespace(type=OfficeType.STATE_LEG_LOWER,state_fips='48',district='001'))
    try:
        assert await provider.fetch_results(race) is rows
        provider._blocked.add('1')
        assert await provider.fetch_results(race) is None
    finally:await provider.aclose()


@pytest.mark.parametrize('field,value',[('test_data',True),('country','CA'),('province','FL'),('election_date','2026-03-03'),('election_scope','Primary'),('election_type','State Senate'),('election_name','Test Senate')])
def test_unverified_identity_never_publishes(field,value):
    payload,binding=sample();payload[field]=value
    with pytest.raises(ValueError):general.records_from_payload(payload,binding)


def test_editorial_winner_and_progress_do_not_certify_or_clinch():
    payload,binding=sample();rows=general.records_from_payload(payload,binding)
    assert len(rows)==2 and all(not r.is_final for r in rows)
    assert all(r.reporting_basis=='source_progress' for r in rows)
    assert not race_calling_service.clinched_from_records(rows)
    assert rows[0].candidate_id==101 and rows[0].source_provider=='civicapi:1'


def test_reviewed_modeled_nonvote_metadata_does_not_block_recorded_measure_votes():
    payload,binding=sample()
    binding['office_type']='BALLOT_MEASURE'
    binding['ignored_nonvote_choices']={'99':dict(name='Estimated Blanks',party='Independent')}
    payload['candidates'].append(dict(candidate_id=99,name='Estimated Blanks',party='Independent',votes=500,percent=83.33))
    parsed=general.records_from_payload(payload,binding)
    assert {r.candidate_id for r in parsed}=={101,102}
    assert sum(r.votes for r in parsed)==100
    payload['candidates'][-1]['name']='Unreviewed option'
    with pytest.raises(ValueError,match='nonvote metadata changed'):
        general.records_from_payload(payload,binding)


def test_changed_roster_or_invalid_counts_are_rejected():
    payload,binding=sample();payload['candidates'][0]['candidate_id']=99
    with pytest.raises(ValueError):general.records_from_payload(payload,binding)
    payload,binding=sample();payload['candidates'][0]['votes']=-1
    with pytest.raises(ValueError):general.records_from_payload(payload,binding)
    payload,binding=sample();payload['percent_reporting']=float('nan')
    with pytest.raises(ValueError):general.records_from_payload(payload,binding)


def test_empty_shell_does_not_create_counted_batch():
    payload,binding=sample()
    for c in payload['candidates']:c.update(votes=0,percent=0)
    assert general.records_from_payload(payload,binding) is None


def test_county_aggregate_is_not_allocated_to_townships():
    payload,binding=sample()
    local=[{k:v for k,v in c.items() if k!='candidate_id'} for c in payload['candidates']]
    payload['region_results']={'county':dict(name='Example County',type='County',fips='48001',candidates=local,percent_reporting=100),
                              'town':dict(name='Sample Town',type='Town',fips=None,candidates=local,percent_reporting=50)}
    geo=dict(allowed_types=['Town'],by_id={},by_name={'sample':'town-native-id'})
    rows=general.records_from_payload(payload,binding,geography=geo)
    assert {r.county_fips for r in rows}=={None,'town-native-id'}
    assert sum(r.votes for r in rows if r.county_fips is None)==100
    assert sum(r.votes for r in rows if r.county_fips=='town-native-id')==100


def test_duplicate_local_units_are_never_double_counted():
    payload,binding=sample();local=[{k:v for k,v in c.items() if k!='candidate_id'} for c in payload['candidates']]
    payload['region_results']={str(n):dict(name='Sample',type='County',fips='48001',candidates=local,percent_reporting=50) for n in (1,2)}
    with pytest.raises(ValueError,match='duplicate reporting unit'):
        general.records_from_payload(payload,binding,geography=dict(allowed_types=['County'],by_id={'48001':'48001'}))


@pytest.mark.asyncio
async def test_shared_official_fetch_is_single_flight_and_client_scoped():
    calls=[]
    async def handler(request):
        calls.append(request.url);await asyncio.sleep(.01)
        return httpx.Response(200,json={'data':[{'id':'one'}]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rows=await asyncio.gather(*(ev.fetch_ballot_items(client,'https://official.example/elections','general') for _ in range(20)))
    assert len(calls)==1 and all(row==[{'id':'one'}] for row in rows)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await ev.fetch_ballot_items(client,'https://official.example/elections','general')
    assert len(calls)==2


@pytest.mark.asyncio
async def test_metadata_failure_and_nonproduction_are_fail_closed():
    for payload,status in [({},503),({'electionDate':general.DATE,'isProduction':False,'name':'2026 General'},200),
                           ({'electionDate':'2026-03-03','isProduction':True,'name':'Primary'},200)]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request:httpx.Response(status,json=payload))) as client:
            with pytest.raises((ValueError,httpx.HTTPError)):
                await ev.verify_general_election(client,'https://official.example','general',general.DATE)


@pytest.mark.asyncio
async def test_fast_race_publishes_while_other_source_is_stalled():
    gate=asyncio.Event();closed=[]
    async def fetch(race):
        if race=='slow':
            try:await gate.wait()
            finally:closed.append(race)
        return race,[]
    stream=live_updater._completed_fetches(fetch,['slow','fast'])
    race,_=await asyncio.wait_for(anext(stream),.2)
    assert race=='fast' and not gate.is_set()
    await stream.aclose()
    assert closed==['slow']


@pytest.mark.asyncio
async def test_state_summary_partitions_are_shared(tmp_path):
    payload,binding=sample();row=copy.deepcopy(payload)
    row.update(id=1,type='US Senate',election_type='General');row.pop('election_scope')
    config=dict(schema_version=1,election_date=general.DATE,races={'10':binding},geographies={})
    path=tmp_path/'registry.json';path.write_text(json.dumps(config))
    calls=[]
    async def handler(request):
        calls.append(request.url);return httpx.Response(200,json={'races':[row]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider=general.CivicGeneralResultsProvider(client,path)
        # Set start budget in this isolated test only; no real network calls.
        async def request(url,**kwargs):return (await client.get(url,**kwargs)).json()
        provider._request=request
        results=await asyncio.gather(*(provider._state_rows('TX') for _ in range(20)))
        assert len(calls)==1 and all('1' in r for r in results)
        await provider.aclose()


@pytest.fixture
def db():
    engine=create_engine('sqlite:///:memory:');Base.metadata.create_all(engine)
    session=sessionmaker(bind=engine)()
    session.add(State(fips='48',name='Texas',abbr='TX',timezone_ids='America/Chicago'))
    office=Office(type=OfficeType.SENATE,state_fips='48');session.add(office);session.flush()
    race=Race(office_id=office.id,election_type=ElectionType.GENERAL,election_date=date(2026,11,3),status=RaceStatus.LIVE,is_rcv=False)
    session.add(race);session.flush()
    session.add_all([Candidate(id=101,race_id=race.id,name='Alice',party='DEM'),Candidate(id=102,race_id=race.id,name='Bob',party='REP')]);session.commit()
    yield session,race
    session.close();engine.dispose()


def test_unmapped_general_batch_is_atomic_and_valid_batches_deduplicate(db):
    session,race=db;now=datetime.now(timezone.utc)
    good=RaceResultRecord('Alice',None,60,.6,.5,False,now)
    bad=RaceResultRecord('Unmapped',None,40,.4,.5,False,now)
    assert live_updater._write_matched_snapshots(session,race,[good,bad],'test')==([],False)
    assert not session.new
    payload,binding=sample();rows=general.records_from_payload(payload,binding)
    matched,_=live_updater._write_matched_snapshots(session,race,rows,'test');assert len(matched)==2
    session.commit();assert session.query(ResultSnapshot).count()==2
    live_updater._write_matched_snapshots(session,race,rows,'test');session.commit()
    assert session.query(ResultSnapshot).count()==2
    assert not live_updater._statewide_snapshot_complete(session,race.id)


def _legislative_race(office_type):
    cands=[SimpleNamespace(id=1,name='Robert Dickey',withdrawn=False),SimpleNamespace(id=2,name='Eugene Allison',withdrawn=False),
           SimpleNamespace(id=3,name='Robert Dickey (I)(Rep)',withdrawn=True)]
    return SimpleNamespace(id=999999,candidates=cands,office=SimpleNamespace(state_fips='13',type=office_type))


def test_complete_legislative_feed_listing_only_the_vote_winner_records_the_other_as_zero():
    now=datetime.now(timezone.utc)
    race=_legislative_race(OfficeType.STATE_LEG_LOWER)
    rows=[RaceResultRecord('Robert Dickey',None,17630,1.0,1.0,False,now)]
    mapped=general.mapped_official_records(race,rows)
    assert {(r.candidate_id,r.votes) for r in mapped}=={(1,17630),(2,0)}
    assert race_calling_service.clinched_from_records(mapped,require_majority=False)


def test_incomplete_or_non_legislative_partial_feeds_are_still_rejected():
    now=datetime.now(timezone.utc)
    legislative=_legislative_race(OfficeType.STATE_LEG_LOWER)
    assert general.mapped_official_records(legislative,[RaceResultRecord('Robert Dickey',None,17630,1.0,0.6,False,now)]) is None      # not fully reported
    assert general.mapped_official_records(legislative,[RaceResultRecord('Robert Dickey',None,17630,0.8,1.0,False,now)]) is None      # shares do not add to 100%
    house=_legislative_race(OfficeType.HOUSE)
    assert general.mapped_official_records(house,[RaceResultRecord('Robert Dickey',None,17630,1.0,1.0,False,now)]) is None            # other offices keep the all-or-none roster check


def test_literal_name_variants_do_not_use_surname_only():
    from ingestion.load_us_general_results import name_forms
    assert name_forms('Robert J. "Rob" Wittman') & name_forms('Rob Wittman')
    assert not name_forms('Alice Smith') & name_forms('Bob Smith')


def test_separate_positions_have_separate_existing_style_race_buttons(db):
    from app.api.routes_state_legislative import legislature_district_races
    session,_=db
    session.add(State(fips='53',name='Washington',abbr='WA',timezone_ids='America/Los_Angeles'))
    for position in ('1','2'):
        office=Office(type=OfficeType.STATE_LEG_LOWER,state_fips='53',district='001',seat_position=position,title='Washington House 1 Position '+position)
        session.add(office);session.flush();session.add(Race(office_id=office.id,election_type=ElectionType.GENERAL,election_date=date(2026,11,3),status=RaceStatus.UPCOMING))
    session.commit()
    data=legislature_district_races('53','lower','001',election='GENERAL',db=session)
    assert len(data['races'])==2
    assert {r['seat_position'] for r in data['races']}=={'1','2'}


@pytest.mark.asyncio
@pytest.mark.parametrize('test_data',[False,True])
async def test_first_counted_summary_requires_runtime_production_attestation(tmp_path,test_data):
    payload,binding=sample()
    summary=copy.deepcopy(payload)
    summary.update(id=1,type='US Senate',election_type='General')
    summary.pop('election_scope');summary.pop('test_data')
    payload['test_data']=test_data
    path=tmp_path/'registry.json'
    path.write_text(json.dumps(dict(schema_version=1,election_date=general.DATE,races={'10':binding},geographies={})))
    provider=general.CivicGeneralResultsProvider(config_path=path)
    race=SimpleNamespace(id=10,election_type=ElectionType.GENERAL,election_date=date(2026,11,3),
        office=SimpleNamespace(state_fips='48',type=OfficeType.SENATE,district=None))
    async def state_rows(state):return {'1':summary}
    async def detail(url,**kwargs):return payload
    provider._state_rows=state_rows;provider._request=detail
    try:
        assert await provider.fetch_results(race) is None
        for _ in range(20):
            if '10' in provider._attested or '10' in provider._blocked:break
            await asyncio.sleep(0)
        rows=await provider.fetch_results(race)
        if test_data:
            assert rows is None and '10' in provider._blocked
        else:
            assert sum(r.votes for r in rows)==100
    finally:await provider.aclose()


@pytest.mark.asyncio
async def test_failed_state_partitions_do_not_retry_for_every_race(tmp_path):
    _,binding=sample();path=tmp_path/'registry.json'
    path.write_text(json.dumps(dict(schema_version=1,election_date=general.DATE,races={'10':binding},geographies={})))
    provider=general.CivicGeneralResultsProvider(config_path=path);calls=[]
    async def failure(url,**kwargs):
        calls.append(url);raise httpx.ConnectError('offline')
    provider._request=failure
    try:
        assert all(row is None for row in await asyncio.gather(*(provider._state_rows('TX') for _ in range(20))))
        assert len(calls)==1
    finally:await provider.aclose()


@pytest.mark.asyncio
async def test_precount_warmup_validates_sources_without_publishing_votes(tmp_path):
    payload,binding=sample()
    for c in payload['candidates']:c.update(votes=0,percent=0)
    path=tmp_path/'registry.json'
    path.write_text(json.dumps(dict(schema_version=1,election_date=general.DATE,races={'10':binding},geographies={})))
    provider=general.CivicGeneralResultsProvider(config_path=path)
    async def detail(url,**kwargs):return payload
    provider._request=detail
    try:
        provider.start_background_tasks();provider.start_background_tasks()
        for _ in range(20):
            if '10' in provider._attested:break
            await asyncio.sleep(0)
        assert '10' in provider._attested and provider._local['10'][1] is None
        assert len(provider._workers)==provider.WORKERS        # started once, however often start_background_tasks is called
        health=general.runtime_snapshot()
        assert any(p['production_details_validated']==1 for p in health['providers'])
    finally:await provider.aclose()


def test_nh_ward_rollup_sums_actual_counts_without_duplicating_parent():
    payload,binding=sample()
    local=[{k:v for k,v in c.items() if k!='candidate_id'} for c in payload['candidates']]
    for n in (1,2):
        key=str(n);name='Sample Ward '+key
        binding['units'][key]=dict(db_id='native-city',source_name=name,source_type='Ward',rollup_group='native-city')
        payload['region_results'][key]=dict(name=name,type='Ward',candidates=local,percent_reporting=50)
    rows=general.records_from_payload(payload,binding)
    assert len(rows)==4
    assert sum(r.votes for r in rows if r.county_fips=='native-city')==200
    binding['units']['2'].pop('rollup_group')
    with pytest.raises(general.LocalResultsError,match='double-count'):
        general.records_from_payload(payload,binding)


def test_official_multi_member_seat_totals_reconcile():
    from pathlib import Path
    root=Path(__file__).resolve().parents[1]/'app/static/data/legislative'
    for file,total in [('33_lower_seats.json',400),('50_lower_seats.json',150),('50_upper_seats.json',30)]:
        data=json.loads((root/file).read_text())
        assert sum(data['districts'].values())==total


def test_georgia_federal_house_does_not_match_state_house_of_same_number():
    def item(name):return dict(name=[dict(languageId='en',text=name)])
    federal=item('US House of Representatives - District 14')
    state=item('State House of Representatives - District 14')
    assert ev.match_contest([federal,state],OfficeType.HOUSE,'14') is federal
    assert ev.match_contest([federal,state],OfficeType.STATE_LEG_LOWER,'014') is state
    assert ev.clean_georgia_candidate_name('Austin Scott (I) (Rep)')=='Austin Scott'
    assert ev.clean_georgia_candidate_name('Brian Jack (I)(Rep)')=='Brian Jack'


def test_party_aliases_preserve_original_candidate_identity():
    from ingestion.load_us_general_results import party_code
    assert party_code('Democratic')==party_code('Dem')==party_code('DEM')=='DEM'
    assert party_code('Republican')==party_code('Rep')==party_code('REP')=='REP'


def test_versioned_roster_detail_requires_unchanged_archive_and_safe_path(tmp_path):
    import hashlib
    from ingestion.load_us_general_results import source_detail
    (tmp_path/'source_details').mkdir()
    (tmp_path/'source_details/1.json').write_text('{"old":true}')
    assert source_detail(tmp_path,1)[0]=={'old':True}
    raw=b'{"current":true}';(tmp_path/'current.json').write_bytes(raw)
    entry=dict(file='current.json',sha256=hashlib.sha256(raw).hexdigest())
    manifest=tmp_path/'current_roster_details.json'
    manifest.write_text(json.dumps({'1':entry}))
    assert source_detail(tmp_path,1)[0]=={'current':True}
    (tmp_path/'current.json').write_text('{}')
    with pytest.raises(ValueError,match='checksum'):source_detail(tmp_path,1)
    entry['file']='../outside.json';manifest.write_text(json.dumps({'1':entry}))
    with pytest.raises(ValueError,match='escaped'):source_detail(tmp_path,1)


@pytest.mark.parametrize('invalid',[None,False,0,-1,'not-an-id'])
def test_missing_or_invalid_source_choice_ids_are_rejected(invalid):
    payload,binding=sample();payload['candidates'][0]['candidate_id']=invalid
    with pytest.raises(ValueError,match='invalid source candidate ID'):
        general.records_from_payload(payload,binding)


@pytest.mark.asyncio
async def test_large_state_keeps_successful_partitions_when_another_fails(tmp_path):
    payload,binding=sample()
    row={**payload,'id':1,'type':'US Senate','election_type':'General'};row.pop('election_scope')
    path=tmp_path/'registry.json'
    path.write_text(json.dumps(dict(schema_version=1,election_date=general.DATE,races={'10':binding},geographies={})))
    provider=general.CivicGeneralResultsProvider(config_path=path);calls=[]
    async def request(url,params):
        calls.append(params)
        if 'query' not in params and 'election_type' not in params:
            return {'races':[{**row,'id':n} for n in range(1000)]}
        if params.get('query')=='State Senate':raise httpx.ConnectError('one chamber unavailable')
        return {'races':[row]}
    provider._request=request
    try:
        rows=await provider._state_rows('TX')
        assert '1' in rows and len(calls)==5
    finally:await provider.aclose()


def test_reviewed_title_alias_does_not_relax_election_identity():
    payload,binding=sample();binding['source_name_aliases']=['Texas United States Senate']
    payload['election_name']='Texas United States Senate'
    assert general.records_from_payload(payload,binding)
    payload['election_date']='2026-03-03'
    with pytest.raises(ValueError):general.records_from_payload(payload,binding)


# ---- detail-read scheduling: statewide contests must not starve behind legislative seats ----------------------------------------------------------------------------
def _provider_with_queues(normal, legislative, high=()):
    from collections import deque

    provider = general.CivicGeneralResultsProvider(config_path=Path('/nonexistent/registry.json'))
    provider._queue, provider._leg_queue, provider._high = deque(normal), deque(legislative), deque(high)
    return provider


def test_statewide_contests_get_most_picks_but_legislative_seats_still_progress():
    provider = _provider_with_queues([f's{i}' for i in range(12)], [f'l{i}' for i in range(12)])
    picks = [provider._next_queued() for _ in range(16)]
    assert sum(p.startswith('s') for p in picks) == 12 and sum(p.startswith('l') for p in picks) == 4      # 3 statewide for every legislative seat
    assert picks[:3] == ['s0', 's1', 's2'] and picks[3] == 'l0'                                            # a legislative backlog never goes first, never starves


def test_priority_contests_come_first_and_either_queue_alone_is_drained():
    provider = _provider_with_queues(['s0'], ['l0'], high=['h0'])
    assert provider._next_queued() == 'h0'
    only_leg = _provider_with_queues([], ['l0', 'l1'])
    assert [only_leg._next_queued(), only_leg._next_queued()] == ['l0', 'l1']
    only_normal = _provider_with_queues(['s0', 's1'], [])
    assert [only_normal._next_queued(), only_normal._next_queued()] == ['s0', 's1']


def test_startup_warmup_serves_statewide_contests_before_legislative_seats():
    rank = general.CivicGeneralResultsProvider._startup_rank
    order = sorted(['STATE_LEG_LOWER', 'BALLOT_MEASURE', 'HOUSE', 'OTHER_STATEWIDE', 'STATE_LEG_UPPER', 'GOVERNOR', 'STATE_HOUSE', 'ATTORNEY_GENERAL'], key=rank)
    assert set(order[:2]) == {'HOUSE', 'GOVERNOR'} and set(order[-3:]) == {'STATE_LEG_LOWER', 'STATE_LEG_UPPER', 'STATE_HOUSE'}
    assert set(order[2:5]) == {'BALLOT_MEASURE', 'OTHER_STATEWIDE', 'ATTORNEY_GENERAL'}


# ---- validations and finished contests survive a restart ------------------------------------------------------------------------------------------------------------
def _registry(tmp_path, source_id='1001'):
    payload, binding = sample()
    binding['source_id'] = source_id
    path = tmp_path / 'registry.json'
    path.write_text(json.dumps(dict(schema_version=1, election_date=general.DATE, races={'10': binding}, geographies={})))
    return path


def _provider(tmp_path, registry, state='state.json'):
    provider = general.CivicGeneralResultsProvider(config_path=registry)            # never persist=True here: that would read the real data/civic_attestation.json
    provider._state_path = tmp_path / state
    provider._load_state()
    return provider


def test_validated_contests_are_restored_after_a_restart_and_unvalidated_ones_are_not(tmp_path):
    registry = _registry(tmp_path)
    first = _provider(tmp_path, registry)
    first._attested['10'] = 1.0
    first._attest_wall['10'] = ('1001', __import__('time').time())
    first._save_state()
    restarted = _provider(tmp_path, registry)
    assert '10' in restarted._attested
    assert _provider(tmp_path, registry, 'missing.json')._attested == {}                         # nothing saved, nothing trusted


@pytest.mark.parametrize('change', ['registry_edited', 'source_id_changed', 'expired', 'quarantined'])
def test_a_changed_registry_source_or_old_entry_is_never_trusted(tmp_path, change):
    import os
    import time

    registry = _registry(tmp_path)
    first = _provider(tmp_path, registry)
    first._attested['10'] = 1.0
    first._attest_wall['10'] = ('1001', time.time() - (general.CivicGeneralResultsProvider.ATTEST_TTL_SECONDS + 5 if change == 'expired' else 0))
    if change == 'quarantined':
        first._blocked.add('10')
    first._save_state()
    if change == 'registry_edited':
        os.utime(registry, ns=(1, registry.stat().st_mtime_ns + 5_000_000))
    if change == 'source_id_changed':                                                           # same registry file, but the saved entry belongs to a different source contest
        saved = json.loads((tmp_path / 'state.json').read_text())
        saved['attested']['10']['source'] = '2002'
        (tmp_path / 'state.json').write_text(json.dumps(saved))
    restarted = _provider(tmp_path, registry)
    assert '10' not in restarted._attested


def test_a_finished_contest_is_not_re_read_every_30_seconds_but_a_priority_refresh_still_goes_through(tmp_path):
    import time

    provider = _provider(tmp_path, _registry(tmp_path))
    provider._loop = object()
    provider._complete['10'] = time.time()
    provider._enqueue('10')
    assert not provider._queue and not provider._leg_queue
    provider._enqueue('10', True)
    assert list(provider._high) == ['10']
    provider._high.clear()
    provider._priority_queued.clear()
    provider._queued.clear()
    provider._complete['10'] = time.time() - (general.CivicGeneralResultsProvider.COMPLETE_TTL_SECONDS + 5)
    provider._enqueue('10')
    assert list(provider._queue) == ['10']                                                      # an old "complete" is re-checked


def test_complete_tolerates_real_rounding_but_not_towns_still_well_short():
    rec = lambda county, pct, votes=10: SimpleNamespace(county_fips=county, pct_reporting=pct, votes=votes)
    complete = general.CivicGeneralResultsProvider._is_complete
    assert complete([rec(None, 1.0), rec('21001', 1.0)])
    assert complete([rec(None, 1.0), rec('21001', 1.0), rec('21002', 0.999)])          # Connecticut's Attorney General: two towns at 99.9%
    assert not complete([rec(None, 1.0), rec('21001', 0.904)])                          # Connecticut's Governor: towns at 90% are still counting
    assert not complete([rec(None, 0.99), rec('21001', 1.0)])                           # the statewide figure itself is short
    assert not complete([rec(None, 1.0), rec('21001', None)]) and not complete([])
    assert not complete([rec(None, 1.0, votes=0)])


@pytest.mark.asyncio
async def test_after_a_restart_unvalidated_contests_are_queued_before_restored_ones(tmp_path):
    payload, binding = sample()
    races = {}
    for rid in ('1', '2', '3'):
        races[rid] = dict(binding, source_id='s' + rid, office_type='OTHER_STATEWIDE')
    path = tmp_path / 'registry.json'
    path.write_text(json.dumps(dict(schema_version=1, election_date=general.DATE, races=races, geographies={})))
    provider = general.CivicGeneralResultsProvider(config_path=path)
    provider._attested['1'] = 1.0                                                              # '1' was validated before the restart
    try:
        provider.start_background_tasks()
        assert list(provider._queue) == ['2', '3', '1']                                          # nothing has run yet: the order is the queue order
    finally:
        await provider.aclose()
