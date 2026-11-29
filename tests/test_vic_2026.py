"""Replay actual 2026 public pages, separately from historical parser fixtures."""
import json
from pathlib import Path

import pytest

from app.services import vec_client as vec, abc_vic_client as abc
from ingestion import australia_parties as parties, build_vic_live_results as live
from tests.test_vic_live import empty_results, AFTER_CLOSE

FIXTURES = Path(__file__).parent/'fixtures'


def html(name):
    return (FIXTURES/f'vec_{name}_2026.html').read_text(encoding='utf-8')


def test_real_2026_district_reversed_tcp_columns_and_inline_status():
    page = vec.parse_district_page_live(html('albert'))
    assert page['formal'] == 14664 and page['enrolment'] == 51117 and page['informal'] == 629
    assert page['elected'] is None
    record = live.district_record(page, {})
    assert record['leader']['name'] == 'Andrew Cook' and record['leader']['partyId'] == 'LIB'
    assert record['finalCount']['candidates'][0]['votes'] == 7447
    assert next(c for c in record['candidates'] if c['name']=='Sonya Semmens')['partyId']=='GRN'
    assert next(c for c in record['candidates'] if c['name']=='Tam Lindrum')['partyId']=='ONP'
    assert record['winner'] is None and not record['declared']


def test_new_published_roster_and_case_sensitive_urls():
    root = vec.find_2026_results_url('<a href="/results/2026-results">Results</a>')
    assert root == vec.BASE+'/results/2026-results/district-election-page'
    links = vec.district_links(html('index'), root)
    assert len(links)==88
    assert links['albert-park'].endswith('/Albert-Park-District-results')
    assert len(vec.region_links(html('regions'),root))==8
    assert not vec.find_2026_results_url('<a href="https://evil.example/results/2026-results">Results</a>')
    vec.verify_district_identity(html('albert'),'Albert Park')
    vec.verify_district_identity('<h1>Frankston District Results</h1>','Frankston')
    with pytest.raises(ValueError): vec.verify_district_identity(html('albert'),'Melbourne')
    assert vec.source_timestamp(html('albert'))=='2026-11-29T09:15:02+11:00'


def test_council_group_totals_are_not_individual_stv_winners():
    r=vec.parse_region_page_live(html('eastern'))
    assert r['formal']==131550 and sum(c['votes'] for c in r['candidates'])==131550
    assert not r['declared'] and not r['electedMembers']
    assert r['ballotBasis']=='group_first_preferences'


def abc_page(data):
    return '<script id="__NEXT_DATA__" type="application/json">'+json.dumps(data)+'</script>'


def abc_data():
    return json.loads((FIXTURES/'abc_vic_2026_calls.json').read_text(encoding='utf-8'))


def test_abc_only_imports_explicit_calls_not_modelled_votes_or_likely_seats():
    d=abc_data(); expected={vec.slug(r['name']) for r in d['results']['electorates']}
    calls=abc.parse(abc_page(d),expected,live.POLL_CLOSE)
    assert len(calls)==58 and calls['ashwood']['partyId']=='LIB'
    assert calls['ashwood']['candidateName']=='Theo Zographos'
    assert 'albert-park' not in calls and 'mill-park' not in calls
    assert all('votes' not in c and c['status']=='PROJECTED' for c in calls.values())
    assert abc.parse(abc_page({'desktop':d,'mobile':d}),expected,live.POLL_CLOSE)==calls
    d['meta']['year']='2022'
    with pytest.raises(ValueError): abc.parse(abc_page(d),expected,live.POLL_CLOSE)


def test_recorded_new_format_refresh_is_atomic_and_preserves_last_good(tmp_path,monkeypatch):
    out=tmp_path/'vic.json';out.write_text(empty_results(),encoding='utf-8')
    monkeypatch.setattr(live,'OUT',out);monkeypatch.setattr(live,'HEALTH',tmp_path/'health.json')
    monkeypatch.setattr(live,'PEOPLE',tmp_path/'no_people.json')
    monkeypatch.setattr(abc,'fetch_calls',lambda *args:{})
    def fetch(url):
        if url==vec.RESULTS_INDEX: return '<a href="/results/2026-results">Results</a>'
        if url.endswith('/district-election-page'): return html('index')
        if url.endswith('/region-election-page'): return html('regions')
        if '/region-summary-page/' in url: return html('eastern')
        if '/Albert-Park-District-results' in url: return html('albert')
        raise ConnectionError('isolated source outage')
    monkeypatch.setattr(vec,'fetch',fetch)
    assert live.refresh(now=AFTER_CLOSE)
    data=json.loads(out.read_text(encoding='utf-8'))
    assert list(data['districts'])==['albert-park'] and len(data['council']['regions'])==8
    assert data['election']['status']=='COUNTING' and not data['election']['final']
    assert data['formal']==14664 and sum(data['seats'].values())==0
    before=out.read_bytes()
    assert not live.refresh(now=AFTER_CLOSE) and before==out.read_bytes()


def test_current_party_names_share_the_existing_palette():
    assert parties.vic_party('The Greens')==parties.vic_party('Australian Greens')
    assert parties.vic_party('One Nation Victoria')==parties.vic_party("Pauline Hanson's One Nation")
