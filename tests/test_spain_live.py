"""Recorded zero-count 2026 public feeds; positive batches below are synthetic.

All writes go to tmp_path. No live network is used by these tests.
"""
import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
import requests

from app.services import spain_live_client as live, spain_results_updater

FIXTURES = Path(__file__).parent/'fixtures/spain_2026_public'
AFTER = datetime(2026,11,29,21,tzinfo=timezone.utc)


@pytest.fixture
def feeds(tmp_path, monkeypatch):
    payloads = {live.url(c,k):json.loads((FIXTURES/f'{c}_{k}.json').read_text(encoding='utf-8'))
                for c in ('congreso','senado') for k in ('resultados','mapa')}
    monkeypatch.setattr(live,'OUT',tmp_path/'results.json')
    monkeypatch.setattr(live,'HEALTH',tmp_path/'health.json')
    live.OUT.write_text((live.DATA/'spain_election_results.json').read_text(encoding='utf-8'),encoding='utf-8')
    return payloads


def fetcher(payloads):
    return lambda address: copy.deepcopy(payloads[address])


def positive(feeds):
    # One synthetic province with two lists. The other 51 remain at zero.
    for chamber in ('congreso','senado'):
        raw = feeds[live.url(chamber,'resultados')]['resultados']
        raw['lastModifiedTime']='2026-11-29T20:30:00Z'
        raw['escrutado']=60
        raw['partidos']=raw['partidos'][:2]
        raw['partidos'][0].update(votos=600,porcentaje=60,escanos=2)
        raw['partidos'][1].update(votos=400,porcentaje=40,escanos=1)
    raw=feeds[live.url('congreso','resultados')]['resultados']
    first=next(z for z in feeds[live.url('congreso','mapa')]['mapa']['zonas'] if z['id_provincia']==28)
    first.update(escrutado=60,partidos=copy.deepcopy(raw['partidos']))
    return feeds


def test_public_zero_feeds_cover_every_current_constituency(feeds):
    snapshot=live.collect(fetcher(feeds))
    assert len(snapshot['provinces'])==52
    assert len(snapshot['senateBindings'])==60
    assert snapshot['senateBindings']['SEN-ES531-FORMENTERA']['nombre']=='Formentera'


def test_pre_close_never_publishes_rehearsal_votes(feeds):
    before=live.OUT.read_bytes()
    assert not live.refresh(datetime(2026,11,28,tzinfo=timezone.utc),fetcher=fetcher(positive(feeds)))
    assert live.OUT.read_bytes()==before
    assert json.loads(live.HEALTH.read_text(encoding='utf-8'))['status']=='waiting_for_poll_close'


def test_zero_counts_after_close_do_not_erase_the_shell(feeds):
    before=live.OUT.read_bytes()
    assert not live.refresh(AFTER,fetcher=fetcher(feeds))
    assert live.OUT.read_bytes()==before


@pytest.mark.parametrize('kind',['year','seats','coverage','duplicate','test','negative'])
def test_bad_batches_preserve_the_last_good_file(feeds,kind):
    positive(feeds)
    raw=feeds[live.url('congreso','resultados')]['resultados']
    zones=feeds[live.url('congreso','mapa')]['mapa']['zonas']
    if kind=='year':raw['anyo']=2023
    elif kind=='seats':raw['escanos_total']=349
    elif kind=='coverage':zones.pop()
    elif kind=='duplicate':zones.append(copy.deepcopy(zones[-1]))
    elif kind=='test':raw['isTest']=True
    elif kind=='negative':raw['partidos'][0]['votos']=-1
    before=live.OUT.read_bytes()
    with pytest.raises(ValueError):live.refresh(AFTER,fetcher=fetcher(feeds))
    assert live.OUT.read_bytes()==before


def test_live_congress_and_senate_seats_publish_without_certifying(feeds):
    assert live.refresh(AFTER,fetcher=fetcher(positive(feeds)))
    data=json.loads(live.OUT.read_text(encoding='utf-8'))
    assert data['meta']['status']=='COUNTING'
    assert data['congress']['votes']==1000
    madrid=next(p for p in data['congress']['provinces'].values() if p['name']=='Madrid')
    zone=next(z for z in feeds[live.url('congreso','mapa')]['mapa']['zonas'] if z['id_provincia']==28)
    assert madrid['votes']==1000 and not madrid['certified'] and madrid['votesLeft']==zone['votos_pendientes']   # the source's own pending figure
    assert data['senate']['reportedSeats']==3
    assert not data['senate']['certified']
    before=live.OUT.read_bytes()
    assert not live.refresh(AFTER,fetcher=fetcher(feeds))
    assert live.OUT.read_bytes()==before


def test_old_positive_source_timestamps_and_outages_do_not_publish(feeds):
    positive(feeds)
    feeds[live.url('congreso','resultados')]['resultados']['lastModifiedTime']='2026-11-25T20:30:00Z'
    before=live.OUT.read_bytes()
    with pytest.raises(ValueError,match='timestamp'):live.refresh(AFTER,fetcher=fetcher(feeds))
    assert live.OUT.read_bytes()==before
    def outage(address):raise requests.Timeout('synthetic outage')
    with pytest.raises(requests.Timeout):live.refresh(AFTER,fetcher=outage)
    assert live.OUT.read_bytes()==before


def test_polling_is_frequent_on_election_night_and_backs_off():
    assert spain_results_updater.refresh_interval(AFTER)==30
    assert spain_results_updater.refresh_interval(datetime(2026,11,27,tzinfo=timezone.utc))==3600
    assert spain_results_updater.refresh_interval(datetime(2026,12,4,tzinfo=timezone.utc))==300


def test_senate_candidate_votes_are_separate_and_one_outage_does_not_block_congress(feeds):
    positive(feeds)
    zone=next(z for z in feeds[live.url('senado','mapa')]['mapa']['zonas'] if z['id_provincia']==28)
    zone['escrutado']=60
    candidate_url=live.url('senado','resultados',zone['nNormalizado'])
    raw=copy.deepcopy(feeds[live.url('senado','resultados')]['resultados'])
    raw['escanos_total']=4
    for i,p in enumerate(raw['partidos']):p.update(orden=i+1,nombre=f'Synthetic candidate {i}',escanos=1)
    feeds[candidate_url]={'resultados':raw}
    assert live.refresh(AFTER,fetcher=fetcher(feeds))
    data=json.loads(live.OUT.read_text(encoding='utf-8'))
    madrid=next(p for p in data['senate']['constituencies'].values() if p['name']=='Madrid')
    assert {c['name'] for c in madrid['candidates']}=={'Synthetic candidate 0','Synthetic candidate 1'}
    assert not madrid['certified']
    old=copy.deepcopy(madrid)
    feeds[live.url('congreso','resultados')]['resultados']['partidos'][0]['votos']=650
    def unavailable(address):
        if address==candidate_url:raise requests.Timeout('one constituency unavailable')
        return copy.deepcopy(feeds[address])
    assert live.refresh(AFTER,fetcher=unavailable)
    data=json.loads(live.OUT.read_text(encoding='utf-8'))
    assert data['congress']['votes']==1050
    assert next(p for p in data['senate']['constituencies'].values() if p['name']=='Madrid')==old
    assert json.loads(live.HEALTH.read_text(encoding='utf-8'))['failedSenateConstituencies']
