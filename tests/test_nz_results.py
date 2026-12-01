"""Recorded official zero previews + clearly synthetic replay batches.

All modified votes stay in test memory/tmp_path. No network or production-data
writes. Preview fixtures captured from public EC XML on 7 November 2026.
"""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from xml.etree import ElementTree as ET

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.services import nz_results_client as source
from app.services.nz_results_updater import Collector,accept_revision
from app.services.nz_results import merge

FIX=Path(__file__).parent/'fixtures/nz_results'
NOW=datetime(2026,11,7,7,tzinfo=timezone.utc)
LATER=datetime(2026,11,28,tzinfo=timezone.utc)


@pytest.fixture
def meta():
    return source.metadata(*( (FIX/name).read_bytes() for name in ('electorates.xml','parties.xml','candidates.xml')),
        set(json.loads((FIX/'geometry_names.json').read_text())))


def national_xml(votes=0,stamp='2026-11-07T19:30:00'):
    root=ET.fromstring((FIX/'election.xml').read_bytes())
    root.set('updated',stamp)
    root.find('./partystatus/party/votes').text=str(votes)
    return ET.tostring(root)


def local_xml(meta,key='1',votes=0,stamp='2026-11-07T19:30:00'):
    root=ET.fromstring((FIX/'e01_e01.xml').read_bytes())
    root.set('e_no',key);root.set('updated',stamp);root.set('final','true')
    roster=root.find('candidatevotes');roster.clear()
    for cid,c in meta['candidates'].items():
        if c['electorate']==key:
            node=ET.SubElement(roster,'candidate',c_no=cid)
            ET.SubElement(node,'votes').text=str(votes if len(roster)==1 else 0)
    root.find('./partyvotes/party/votes').text=str(votes)
    return ET.tostring(root)


def test_official_roster_covers_all_geography_and_choices(meta):
    assert len(meta['electorates'])==71
    assert len(meta['candidates'])==530
    assert sum(c['electorate']!='0' for c in meta['candidates'].values())==469
    assert sum(p['registered'] for p in meta['parties'].values())==17
    assert {'Mount Albert','Mount Maunganui','Mount Roskill'}<=set(e['name'] for e in meta['electorates'].values())


def test_zero_final_preview_never_creates_a_winner_or_certification(meta):
    n=source.national((FIX/'election.xml').read_bytes(),meta,NOW)
    e=source.electorate(local_xml(meta), '1',meta,NOW)
    assert e['sourceFinal'] and not e['available'] and not e['isFinal']
    assert not n['available'] and not n['allocationAvailable'] and not n['isFinal']


@pytest.mark.parametrize('stamp,now',[
    ('2026-11-07T17:00:00',NOW),
    ('2026-11-07T19:30:00',datetime(2026,11,7,5,59,tzinfo=timezone.utc)),
    ('2023-10-14T21:00:00',NOW),('2026-11-08T19:00:00',NOW),
])
def test_preclose_old_election_and_future_counts_are_rejected(meta,stamp,now):
    with pytest.raises(ValueError):source.national(national_xml(100,stamp),meta,now)


def test_changed_batch_and_downward_correction_accepted_but_old_revision_is_not(meta):
    first=source.national(national_xml(100),meta,NOW)
    second=source.national(national_xml(90,'2026-11-07T19:31:00'),meta,NOW)
    assert accept_revision(second,first)['totalVotes']==90
    with pytest.raises(ValueError):accept_revision(first,second)
    with pytest.raises(ValueError):accept_revision(source.national(national_xml(0,'2026-11-07T19:32:00'),meta,NOW),second)


def test_unknown_candidate_and_missing_choice_are_rejected(meta):
    root=ET.fromstring(local_xml(meta, votes=100));root.find('./candidatevotes/candidate').set('c_no','999999')
    with pytest.raises(ValueError):source.electorate(ET.tostring(root),'1',meta,NOW)
    root=ET.fromstring(local_xml(meta));root.find('partyvotes').remove(root.find('./partyvotes/party'))
    with pytest.raises(ValueError):source.electorate(ET.tostring(root),'1',meta,NOW)


@pytest.mark.parametrize('body',[b'<html>blocked</html>',b'<!DOCTYPE x [<!ENTITY x "bomb">]><election/>',b'<election environment="test"/>',b'<election'])
def test_bad_response_cannot_be_accepted_as_results(meta,body):
    with pytest.raises((ValueError,ET.ParseError)):source.national(body,meta,NOW)


def live(meta):
    n=source.national(national_xml(100),meta,NOW)
    e=source.electorate(local_xml(meta,votes=100),'1',meta,NOW)
    return dict(source=source.BASE,metadata=meta,national=n,electorates={'1':e},lastSuccess=NOW.isoformat(),
        errors={},coverage=dict(expected=71,loaded=1,reporting=1),revision='test-revision')


def test_api_merge_preserves_polls_photos_and_real_vote_denominators(meta):
    base=json.loads((FIX/'presentation.json').read_text())
    before=deepcopy(base)
    merged=merge(base,live(meta),now=NOW)
    assert base==before
    assert merged['partyVote']['polls']==base['partyVote']['polls']
    assert merged['totalVotes']==100 and not merged['isFinal']
    assert len(merged['electorates'])==71 and len(merged['partyVote']['parties'])==17
    assert sum(len(e['candidates']) for e in merged['electorates'])==469
    assert sum(p['votes'] for p in merged['partyVote']['parties'])==100
    assert next(p for p in merged['partyVote']['parties'] if p['name']=='National')['photo']==next(p for p in base['partyVote']['parties'] if p['name']=='National')['photo']
    e=next(e for e in merged['electorates'] if e['sourceId']=='1')
    assert e['totalVotes']==100 and e['leadingParty'] is not None
    assert all(c['votes'] is None for e in merged['electorates'] if e['sourceId']!='1' for c in e['candidates'])
    # No ordinary-vote model can call an MMP government or bound special votes.
    assert merged['projection'] is None or not merged['projection']['eligibleForCall']


def official_national(meta,finals=71):
    root=ET.fromstring(national_xml(100,'2026-11-27T00:00:00'))
    root.find('./statistics/percent_voting_places_counted').text='100.0'
    root.find('./statistics/total_voting_places_counted').text='10'
    root.find('./statistics/total_electorates_final').text=str(finals)
    p=root.find('./partystatus/party')
    p.find('party_seats').text='48';p.find('candidate_seats').text='72';p.find('total_seats').text='120'
    return source.national(ET.tostring(root),meta,LATER)


def official_local(meta,votes=100):
    root=ET.fromstring(local_xml(meta,votes=votes,stamp='2026-11-27T00:00:00'))
    root.find('./statistics/percent_voting_places_counted').text='100.0'
    root.find('./statistics/total_voting_places_counted').text='10'
    total=root.find('./statistics/total_voting_places')
    if total is not None:total.text='10'
    return source.electorate(ET.tostring(root),'1',meta,LATER)


def test_the_official_count_is_final_and_decides_its_seats(meta):
    assert source.BASE.endswith('/electionresults_2026/xml/')
    data=live(meta);data['national']=official_national(meta);data['electorates']={'1':official_local(meta,votes=1)}
    merged=merge(json.loads((FIX/'presentation.json').read_text()),data,now=LATER)
    assert merged['isFinal'] and merged['specialVotesComplete'] and not merged['seatsProvisional'] and merged['feedStatus']=='Official results'
    assert not merged['stale'] and not merged['isLive'] and not (merged['callCharacterization'] or {}).get('state')      # long after retrieval: still current
    assert merged['voteEstimate']['remainingVotes']==0 and merged['voteEstimate']['countedPct']==100 and merged['projection'] is None
    e=next(e for e in merged['electorates'] if e['sourceId']=='1')
    assert e['isFinal'] and e['called'] and not e['stale'] and e['winner']['party']==e['leadingParty']       # one vote decides it


def test_an_unfinished_or_preliminary_count_is_never_final(meta,monkeypatch):
    assert not official_national(meta,finals=70)['isFinal']
    monkeypatch.setattr(source,'BASE','https://electionresults.govt.nz/electionresults_2026_preliminary/xml/')
    assert not official_national(meta)['isFinal'] and not official_local(meta)['isFinal']


def test_source_allocation_is_provisional_and_not_dhondt(meta):
    root=ET.fromstring(national_xml(100))
    p=root.find('./partystatus/party')
    p.find('party_seats').text='49';p.find('candidate_seats').text='72';p.find('total_seats').text='121'
    data=live(meta);data['national']=source.national(ET.tostring(root),meta,NOW)
    merged=merge(json.loads((FIX/'presentation.json').read_text()),data,now=NOW)
    assert merged['totalSeats']==121 and merged['listSeats']==49 and merged['majoritySeats']==61
    assert merged['seatsProvisional'] and not merged['isFinal']


def test_conditional_get_reuses_validated_xml_body(tmp_path):
    seen=[]
    def handler(request):
        seen.append(request.headers.get('if-none-match'))
        return httpx.Response(304) if len(seen)>1 else httpx.Response(200,content=(FIX/'election.xml').read_bytes(),headers={'ETag':'"v1"'})
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            collector=Collector(c,data_dir=tmp_path,status_path=tmp_path/'status.json')
            assert await collector.get('election.xml')==await collector.get('election.xml')
    asyncio.run(run())
    assert seen==[None,'"v1"']


def test_local_failure_preserves_last_good_count_while_national_updates(meta,tmp_path,monkeypatch):
    monkeypatch.setattr('app.services.nz_results_updater.record_batch',lambda *a,**k:2)
    def handler(request):
        path=request.url.path
        if path.endswith('statistics.xml'):return httpx.Response(200,content=(FIX/'statistics.xml').read_bytes())
        if path.endswith('election.xml'):return httpx.Response(200,content=national_xml(120))
        if path.endswith('/e01.xml'):return httpx.Response(503)
        key=str(int(path.split('/')[-1][1:3]))
        return httpx.Response(200,content=local_xml(meta,key))
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            collector=Collector(c,data_dir=tmp_path,status_path=tmp_path/'status.json')
            collector.meta=meta;collector.last=live(meta)
            status=await collector.refresh(NOW)
            assert status['coverage']['loaded']==71 and status['coverage']['failed']==1
            assert collector.last['national']['totalVotes']==120
            assert collector.last['electorates']['1']['candidateVotes']==live(meta)['electorates']['1']['candidateVotes']
            assert '1' in status['errors']
    asyncio.run(run())


def test_results_route_is_dynamic_and_does_not_cache_votes(meta,monkeypatch):
    from app.api import routes_nz
    expected=merge(json.loads((FIX/'presentation.json').read_text()),live(meta),now=NOW)
    monkeypatch.setattr(routes_nz,'current_results',lambda:expected)
    app=FastAPI();app.include_router(routes_nz.router)
    response=TestClient(app).get('/api/nz/results')
    assert response.status_code==200 and response.headers['cache-control']=='no-store'
    assert response.json()['totalVotes']==100
