"""Victoria (VEC) live-results pulling, tested on a real 2022 district page fragment."""
import json
import pytest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.services import vec_client as vec
from app.services import vic_updater
from ingestion import build_vic_live_results as live

FIXTURE = Path(__file__).parent / "fixtures" / "vec_albert_park_2022.html"
DATA = Path(__file__).resolve().parents[1] / "app" / "static" / "data" / "australia_vic_election_results.json"
AFTER_CLOSE = datetime(2026,11,28,20,tzinfo=ZoneInfo('Australia/Melbourne'))


@pytest.fixture(autouse=True)
def isolated_health(tmp_path, monkeypatch):
    monkeypatch.setattr(live, 'HEALTH', tmp_path/'health.json')
    monkeypatch.setattr(live.abc, 'fetch_calls', lambda *args: {})


def empty_results():
    data=json.loads(DATA.read_text(encoding='utf-8'))
    data['districts']={}
    for key in ['seats','firstPrefs','formal','council','projectedSeats','voteEstimate','districtVoteEstimates']: data.pop(key,None)
    data['election'].update(status='SCHEDULED',final=False,declaredSeats=0)
    for key in ['resultsUrl','indexSourceUpdated','sourceUpdated','lastRetrieved']:
        data['election'].pop(key,None)
    return json.dumps(data)


def page():
    return FIXTURE.read_text(encoding="utf-8")


def test_status_block_and_elected_member():
    s = vec.parse_district_status(page())
    assert s == {"enrolment": 48788, "formal": 39110, "informal": 1396,
                 "elected": {"name": "Nina Taylor", "party": "Australian Labor Party - Victorian Branch"}}


def test_live_page_reads_first_prefs_and_final_count():
    p = vec.parse_district_page_live(page())
    assert len(p["candidates"]) == 8 and p["candidates"][1]["votes"] == 14254
    assert [c["votes"] for c in p["final"]] == [23916, 15194]


def test_page_with_no_count_yet_has_no_candidates():
    assert vec.parse_district_page_live("<html><body>Results will be published here</body></html>")["candidates"] == []


def test_rehearsal_and_inconsistent_counts_are_rejected():
    with pytest.raises(ValueError, match='rehearsal/test'):
        vec.parse_district_page_live('<h1>Test results</h1>'+page())
    with pytest.raises(ValueError, match='reconcile'):
        vec.parse_district_page_live(page().replace('39110', '39111'))


def test_district_record_declared_vs_provisional():
    p = vec.parse_district_page_live(page())
    rec = live.district_record(dict(p), {})
    assert rec["declared"] and rec["winner"]["name"] == "Nina Taylor" and rec["decidedOn"] == "preferences"
    p2 = vec.parse_district_page_live(page())
    p2["elected"] = None
    rec2 = live.district_record(p2, {})
    assert not rec2["declared"] and rec2["winner"] is None and rec2["leader"]["name"] == "Nina Taylor"


def test_discovery_only_finds_a_2026_results_page():
    assert vec.find_2026_results_url('<a href="/results/state-election-results/2022-state-election-results">') is None
    assert vec.find_2026_results_url('<a href="/results/state-election-results/2026-state-election-results">') == (
        "https://www.vec.vic.gov.au/results/state-election-results/2026-state-election-results")


def test_district_url_matches_2022_layout():
    assert vec.district_url("https://x/r", "Albert Park") == "https://x/r/results-by-district/albert-park-district-results"


def test_refresh_does_nothing_before_results_are_published(tmp_path, monkeypatch):
    out = tmp_path / "vic.json"
    out.write_text(empty_results(), encoding="utf-8")
    monkeypatch.setattr(live, "OUT", out)
    monkeypatch.setattr(vec, "fetch", lambda url: "<html></html>")
    assert live.refresh() is False
    assert json.loads(out.read_text(encoding="utf-8"))["districts"] == {}


def test_refresh_writes_counting_status_until_every_district_is_declared(tmp_path, monkeypatch):
    out = tmp_path / "vic.json"
    out.write_text(empty_results(), encoding="utf-8")
    monkeypatch.setattr(live, "OUT", out)

    def fake_fetch(url):
        if url == vec.RESULTS_INDEX:
            return '<a href="/results/state-election-results/2026-state-election-results">'
        return page()

    monkeypatch.setattr(vec, "fetch", fake_fetch)
    # A real historical fragment exercises the parser on a simulated future
    # election night. It is never written into the application data file.
    assert live.refresh(now=AFTER_CLOSE) is True
    data = json.loads(out.read_text(encoding="utf-8"))
    assert len(data["districts"]) == 88 and data["election"]["status"] == "FINAL" and data["election"]["final"]
    assert sum(data["seats"].values()) == 88


def test_updater_cadence():
    mel = ZoneInfo("Australia/Melbourne")
    assert vic_updater.refresh_interval(datetime(2026, 10, 15, 12, tzinfo=mel)).total_seconds() == 3600
    assert vic_updater.refresh_interval(datetime(2026, 11, 28, 20, tzinfo=mel)).total_seconds() == 60
    assert vic_updater.refresh_interval(datetime(2026, 12, 5, 12, tzinfo=mel)).total_seconds() == 600


def test_discovery_handles_absolute_single_quoted_links_and_rejects_foreign_hosts():
    assert vec.find_2026_results_url("<a href='https://www.vec.vic.gov.au/results/state-election-results/2026-state-election-results'>")
    assert vec.find_2026_results_url("<a href='https://example.org/results/state-election-results/2026-state-election-results'>") is None


def test_official_apex_host_and_trailing_slash_do_not_break_district_urls():
    root='https://www.vec.vic.gov.au/results/state-election-results/2026-state-election-results'
    found=vec.find_2026_results_url("<a href='"+root.replace('www.','')+"/#results'>Results</a>")
    assert found==root
    assert vec.district_url(found+'/', 'Albert Park')==root+'/results-by-district/albert-park-district-results'
    assert vec.find_2026_results_url("<a href='https://www.vec.vic.gov.au:8443/results/state-election-results/2026-state-election-results'>") is None
    assert vec.find_2026_results_url("<a href='https://user@www.vec.vic.gov.au/results/state-election-results/2026-state-election-results'>") is None


def test_poll_close_is_november_28_at_two_am_eastern():
    eastern=live.POLL_CLOSE.astimezone(ZoneInfo('America/New_York'))
    assert eastern.isoformat()=='2026-11-28T02:00:00-05:00'


def test_full_assembly_and_council_replay_uses_only_explicit_declarations(tmp_path,monkeypatch):
    out=tmp_path/'vic.json'
    out.write_text(empty_results(),encoding='utf-8')
    monkeypatch.setattr(live,'OUT',out)
    root='https://www.vec.vic.gov.au/results/state-election-results/2026-state-election-results'
    regions=['eastern-victoria','north-eastern-metropolitan','northern-metropolitan','northern-victoria',
        'south-eastern-metropolitan','southern-metropolitan','western-metropolitan','western-victoria']
    council_page=(FIXTURE.parent/'vec_eastern_victoria_2022.html').read_text(encoding='utf-8')
    def fetch(url):
        if url==vec.RESULTS_INDEX:return '<a href="'+root+'">Results</a>'
        if url==root:return ''.join('<a href="'+root+'/results-by-region/'+r+'-region-results">'+r+' results</a>' for r in regions)
        return council_page if '/results-by-region/' in url else page()
    monkeypatch.setattr(vec,'fetch',fetch)
    assert live.refresh(now=AFTER_CLOSE)
    result=json.loads(out.read_text())
    assert len(result['districts'])==88 and sum(result['seats'].values())==88
    assert len(result['council']['regions'])==8
    assert result['council']['declaredSeats']==40 and result['council']['final']
    # This is a schema/pipeline replay of historical fixtures in tmp_path, not
    # a claim that the unpublished 2026 pages have been verified.


def test_zero_vote_placeholder_is_not_counting():
    p = vec.parse_district_page_live(page())
    for candidate in p['candidates']: candidate['votes']=0
    assert live.district_record(p,{}) is None


def test_council_parser_reads_real_first_preferences_and_explicit_stv_declarations():
    html=(FIXTURE.parent/'vec_eastern_victoria_2022.html').read_text(encoding='utf-8')
    p=vec.parse_region_page_live(html)
    assert p['formal']==473318 and sum(c['votes'] for c in p['candidates'])==473318
    assert len(p['electedMembers'])==5 and p['declared']
    assert p['electedMembers'][0]['name']=='Renee Heath'
    no_declarations=html.replace('Elected members','Count pending')
    partial=vec.parse_region_page_live(no_declarations)
    assert partial['candidates'] and not partial['declared'] and partial['electedMembers']==[]


def test_council_links_cannot_reuse_past_election_pages():
    root='https://www.vec.vic.gov.au/results/state-election-results/2026-state-election-results'
    html='<a href="'+root+'/results-by-region/eastern-victoria-region-results">Eastern Victoria Region results</a>'
    html+='<a href="'+root.replace('2026','2022')+'/results-by-region/western-victoria-region-results">Western Victoria Region results</a>'
    assert set(vec.region_links(html,root))=={'eastern-victoria'}


def test_pre_poll_close_rejects_rehearsal_and_empty_refresh_retains_last_good(tmp_path,monkeypatch):
    out=tmp_path/'vic.json'
    out.write_text(empty_results(),encoding='utf-8')
    monkeypatch.setattr(live,'OUT',out)
    monkeypatch.setattr(vec,'fetch',lambda url: '<a href="/results/state-election-results/2026-state-election-results">' if url==vec.RESULTS_INDEX else page())
    assert live.refresh(now=datetime(2026,11,25,20,tzinfo=ZoneInfo('Australia/Melbourne'))) is False
    assert live.refresh(now=AFTER_CLOSE) is True
    previous=out.read_bytes()
    assert live.refresh(now=AFTER_CLOSE) is False
    assert out.read_bytes()==previous
    monkeypatch.setattr(vec,'fetch',lambda url: '<a href="/results/state-election-results/2026-state-election-results">' if url==vec.RESULTS_INDEX else '<p>Unavailable</p>')
    assert live.refresh(now=AFTER_CLOSE) is False
    assert out.read_bytes()==previous
