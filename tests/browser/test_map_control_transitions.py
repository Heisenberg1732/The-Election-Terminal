"""Map animations preserve final colours, selection, controls and reduced motion.

The isolated server has background collectors disabled. Browser-only test
responses supply live results; no production election data is changed.
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path('C:/Program Files/Google/Chrome/Application/chrome.exe')
pytestmark = pytest.mark.skipif(not CHROME.exists() or not (ROOT / 'data/election.db').exists(), reason='requires Chrome and local map assets')


@pytest.fixture(scope='module')
def readonly_server():
    existing = os.environ.get('ELECTION_TEST_SERVER_URL')
    if existing:
        yield existing.rstrip('/')
        return
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    process = subprocess.Popen([sys.executable, '-B', '-m', 'uvicorn', 'app.main:app', '--lifespan', 'off', '--host', '127.0.0.1', '--port', str(port)],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f'http://127.0.0.1:{port}'
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(url, timeout=2).close()
                break
            except OSError:
                if process.poll() is not None:
                    pytest.fail('isolated map server exited')
                time.sleep(.2)
        else:
            pytest.fail('isolated map server did not start')
        yield url
    finally:
        process.terminate()
        process.wait(timeout=10)


@pytest.fixture
def browser_page(readonly_server):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
        page = browser.new_page(viewport={'width': 1440, 'height': 1000}, reduced_motion='no-preference')
        page.errors = []
        page.on('pageerror', lambda error: page.errors.append(str(error)))
        # Audit real animation calls rather than merely checking CSS classes.
        page.add_init_script('''window.motionCalls=[];
          const original=Element.prototype.animate;
          Element.prototype.animate=function(frames,options){
            const animation=original.call(this,frames,options);
            window.motionCalls.push({el:this,frames,options,animation});return animation;
          };''')
        page.goto(readonly_server)
        page.wait_for_function("typeof enterIsraelFromWorld==='function' && typeof enterDenmarkFromWorld==='function'", timeout=60000)
        yield page
        browser.close()


def enter_israel(page):
    ids = [f['id'] for f in json.loads((ROOT / 'app/static/data/israel_regions.geojson').read_text(encoding='utf-8'))['features']]
    page.evaluate('''async ids => {
      await fetchIsraelResults(); // finish the eager request before installing this test's fixture
      israelResults={electionDate:'2026-10-27',pollsClose:'2026-10-01T22:00:00+02:00',totalSeats:120,isFinal:false,isLive:true,
        turnout:{eligibleVoters:10000,validVotes:100*ids.length,percentReporting:50},
        parties:[{name:'Likud',color:'#0038B8',votes:60*ids.length,pct:60},{name:'Yashar',color:'#C8102E',votes:40*ids.length,pct:40}],
        districts:ids.map(id=>({id,votesByParty:{Likud:60,Yashar:40},totalVotes:100,leadingParty:'Likud',countedShare:.5}))};
      israelResultsHolder.value=israelResults;israelResultsHolder.at=Date.now();
      enterIsraelFromWorld();
    }''', ids)
    page.locator('path.israel-region-path').first.wait_for(state='visible')
    page.wait_for_timeout(700)
    page.evaluate('window.motionCalls=[]')


def pillars(page):
    """How many areas the 3D Population Map is standing up (0: the flat map is showing)."""
    return page.evaluate('Object.keys(JSON.parse(document.getElementById("population3d")?.getAttribute("data-scene") || "{}").units || {}).length')


def map_type(page, value):
    page.locator(f'#map-type-toggle button[data-map-type="{value}"]').click()


def wait_for_pillars(page, least=1):
    page.wait_for_function('n => Object.keys(JSON.parse(document.getElementById("population3d")?.getAttribute("data-scene") || "{}").units || {}).length >= n',
                           arg=least, timeout=60000)


def test_shading_interpolates_on_geography(browser_page):
    page = browser_page
    enter_israel(page)
    selector = 'path.israel-region-path'
    for mode in ('RAW', 'VOTES_LEFT', 'MARGIN'):
        page.evaluate('window.motionCalls=[]')
        page.locator(f'#color-mode-toggle button[data-mode="{mode}"]').click()
        page.wait_for_function("motionCalls.some(c=>c.frames[0].fill)")
        assert page.evaluate('motionCalls.filter(c=>c.frames[0].fill).every(c=>c.options.duration===600)')
        page.wait_for_timeout(750)
        assert page.evaluate('''selector => [...document.querySelectorAll(selector)].every(el =>
          d3.color(getComputedStyle(el).fill).formatHex()===d3.color(el.getAttribute('fill')).formatHex())''', selector)
    assert not page.errors


def test_map_type_switch_keeps_the_detail_card_and_rapid_clicks_settle(browser_page):
    page = browser_page
    enter_israel(page)
    # Keep a real detail card open; switching the map type must not replace its contents.
    page.locator('path.israel-region-path').first.dispatch_event('click')
    selected = page.locator('#israel-region-detail').get_attribute('data-israel-district-id')
    areas = page.locator('path.israel-region-path').count()
    map_type(page, 'POPULATION3D')
    wait_for_pillars(page, areas)
    assert page.locator('#israel-region-detail').get_attribute('data-israel-district-id') == selected
    map_type(page, 'GEOGRAPHIC')
    page.wait_for_function('!document.getElementById("population3d")')      # the land settles first (population_3d.js, startOutro)
    page.evaluate('''() => {
      for(const view of ['POPULATION3D','GEOGRAPHIC','POPULATION3D','GEOGRAPHIC','POPULATION3D'])
        document.querySelector(`#map-type-toggle button[data-map-type="${view}"]`).click();
      for(const mode of ['RAW','VOTES_LEFT','MARGIN'])
        document.querySelector(`#color-mode-toggle button[data-mode="${mode}"]`).click();
    }''')
    wait_for_pillars(page, areas)
    page.wait_for_timeout(1400)
    assert page.evaluate("Population3D.chosen && countyColorMode==='MARGIN'")
    assert page.locator('#population3d').count() == 1
    assert page.locator('.map-view-ghost').count() == 0
    assert page.evaluate("document.querySelectorAll('[id^=map-transition-]').length===0")
    assert not page.errors


def test_reduced_motion_applies_controls_without_animation(browser_page):
    page = browser_page
    enter_israel(page)
    page.emulate_media(reduced_motion='reduce')
    page.locator('#color-mode-toggle button[data-mode="RAW"]').click()
    map_type(page, 'POPULATION3D')
    wait_for_pillars(page)
    assert page.evaluate("Population3D.chosen && countyColorMode==='RAW'")
    assert page.evaluate('motionCalls.length===0')
    assert page.locator('.map-view-ghost').count() == 0
    assert not page.errors


def test_second_country_stands_up_in_3d(browser_page):
    page = browser_page
    page.evaluate('enterPeruFromWorld()')
    page.locator('#peru-office-toggle button[data-office="PRESIDENT"]').click()
    page.locator('.peru-layer path').first.wait_for(state='visible', timeout=30000)
    page.wait_for_timeout(600)
    map_type(page, 'POPULATION3D')
    wait_for_pillars(page, 20)
    page.evaluate('backToWorldMap()')
    page.wait_for_function('!document.getElementById("population3d") && !Population3D.chosen')
    assert not page.errors


def test_us_state_switch_preserves_fullscreen_and_pen_canvas(browser_page):
    page = browser_page
    page.evaluate('enterUnitedStatesFromWorld()')
    page.wait_for_function("document.querySelectorAll('path.state-path').length>40")
    page.evaluate('''() => {
      const state=[...document.querySelectorAll('path.state-path')].find(el=>el.__data__.properties.abbr==='MI');
      state.dispatchEvent(new MouseEvent('click',{bubbles:true}));
    }''')
    page.locator('path.county-path').first.wait_for(state='visible', timeout=30000)
    page.wait_for_timeout(800)
    page.locator('#fullscreen-btn').click()
    page.wait_for_function('!!document.fullscreenElement')
    page.wait_for_timeout(250)  # native fullscreen resize cancels old animation snapshots
    page.evaluate('window.savedPenCanvas=document.getElementById("pen-canvas"); window.savedMapSvg=svg.node()')
    map_type(page, 'POPULATION3D')
    wait_for_pillars(page, 83)
    assert page.evaluate("!!document.fullscreenElement")
    assert page.evaluate('document.getElementById("pen-canvas")===savedPenCanvas && svg.node()===savedMapSvg')
    page.evaluate('switchStateOfficeType("GOVERNOR")')
    page.wait_for_function("currentOfficeType==='GOVERNOR'")
    page.wait_for_timeout(900)
    wait_for_pillars(page, 83)
    assert page.locator('.map-view-ghost').count() == 0
    assert page.evaluate('document.getElementById("pen-canvas")===savedPenCanvas && svg.node()===savedMapSvg && !!document.fullscreenElement')
    assert not page.errors


def test_texas_primary_entry_and_delayed_party_switch_animate_real_county_colours(browser_page):
    page = browser_page
    base = page.url.rstrip('/')
    races = page.request.get(base + '/api/state/48/races').json()
    primaries = [r for r in races if r['office_type'] == 'SENATE' and r['election_type'] == 'PRIMARY' and not r.get('is_runoff')]
    dem = next(r['id'] for r in primaries if r['party'] == 'DEM')
    rep = next(r['id'] for r in primaries if r['party'] == 'REP')
    page.goto(base + f'/state/48?race={dem}')
    try:
        page.wait_for_function("selectedRaceId===Number(new URL(location.href).searchParams.get('race')) && document.querySelectorAll('path.county-path').length>250", timeout=60000)
    except Exception:
        pytest.fail(str(page.evaluate("({url:location.href,selectedRaceId,currentStateFips,paths:document.querySelectorAll('path.county-path').length,errors:window.motionCalls.length})")) + str(page.errors))
    page.wait_for_function("motionCalls.some(c=>c.el.matches('path.county-path') && c.frames[0].fill && d3.color(c.frames[0].fill).formatHex()===NO_RESULT_COLOR)", timeout=30000)
    page.wait_for_timeout(750)
    assert page.locator('#race-list li.selected').get_attribute('data-race-id') == str(dem)

    def delayed_counties(route):
        response = route.fetch()
        time.sleep(1.6)  # longer than a cached shading toggle's observation window
        route.fulfill(response=response)
    page.route(f'**/api/state/48/counties.geojson?race_id={rep}', delayed_counties)
    page.evaluate('window.motionCalls=[]')
    page.locator(f'#race-list li[data-race-id="{rep}"]').click()
    page.wait_for_function("motionCalls.some(c=>c.el.matches('path.county-path') && c.frames[0].fill)", timeout=30000)
    assert page.evaluate("motionCalls.filter(c=>c.el.matches('path.county-path') && c.frames[0].fill).every(c=>c.options.duration===240)")
    page.wait_for_timeout(750)
    assert page.evaluate('selectedRaceId') == rep
    assert page.evaluate('''() => [...document.querySelectorAll('path.county-path')].every(el =>
      d3.color(getComputedStyle(el).fill).formatHex()===d3.color(el.getAttribute('fill')).formatHex())''')
    assert page.locator('.map-view-ghost').count() == 0
    assert not page.errors


def test_israel_final_summary_shows_seat_losses_and_visible_100_percent(browser_page):
    page = browser_page
    enter_israel(page)
    page.evaluate('''() => {
      israelResults.isFinal=true;israelResults.isLive=false;
      israelResults.turnout.percentReporting=98.4;
      israelResults.parties[0].seats=26;israelResults.parties[0].lastElectionSeats=32;israelResults.parties[0].seatChange=null;
      israelResults.parties[1].seats=7;israelResults.parties[1].lastElectionSeats=6;israelResults.parties[1].seatChange=1;
      renderIsraelNationalSummary();
    }''')
    page.wait_for_timeout(150)
    rows = page.locator('#israel-candidate-list .candidate-row')
    assert '6 seats' in rows.first.inner_text()
    assert rows.first.locator('.seat-change.down').count() == 1
    assert rows.nth(1).locator('.seat-change.up').count() == 1
    status = page.locator('#israel-candidate-list > .reporting')
    page.wait_for_function("document.querySelector('#israel-candidate-list > .reporting').textContent.includes('100%')")
    assert status.is_visible() and '100%' in status.inner_text()
    assert page.evaluate('israelCountedShare()') == 1
    assert page.locator('#israel-candidate-list > .reporting-bar .reporting-bar-fill').evaluate('e=>e.style.width') == '100%'
    page.evaluate('israelResults.isFinal=false')
    assert page.evaluate('israelCountedShare()') == pytest.approx(.984)
    assert not page.errors


def test_international_portraits_use_explicit_map_colours_including_independents(browser_page):
    page = browser_page
    result = page.evaluate('''() => {
      const candidate={name:'Independent Example',party:'Independent',nominatedBy:'Independent',affiliation:'Independent',
        color:'#6a3d9a',photo:'/static/images/candidates/41.png',abbr:'EX',leader:'Example',number:999};
      const renderers=[franceCandidateRowHtml,sloveniaCandidateRowHtml,mongoliaCandidateRowHtml,
        presidentialCandidateRowHtml,elsalvadorCandidateRowHtml,elsalvadorPartyRowHtml,bulgariaCandidateRowHtml];
      const colors=renderers.map(render=>{const div=document.createElement('div');div.innerHTML=render(candidate);
        return div.querySelector('img.candidate-photo').style.backgroundColor;});
      bulgariaRoster[999]=candidate;
      const div=document.createElement('div');div.innerHTML=bulgariaPresidentPhotoHtml(999);
      colors.push(div.querySelector('img').style.backgroundColor);delete bulgariaRoster[999];
      return colors;
    }''')
    assert result == ['rgb(106, 61, 154)'] * 8
    assert not page.errors


def test_tooltip_portrait_retains_the_map_swatch_colour(browser_page):
    page = browser_page
    result = page.evaluate('''() => {
      document.getElementById('peru-candidate-list').innerHTML='<div class="candidate-row"><span><img class="candidate-photo" src="/static/images/candidates/41.png" style="background:rgb(1,2,3)">Independent Example (EX)</span></div>';
      tooltip.innerHTML='<div class="tooltip-candidate"><span class="candidate-photo" style="background:rgb(106,61,154)"></span>EX: 10 votes</div>';
      return tooltip.querySelector('img').style.backgroundColor;
    }''')
    assert result == 'rgb(106, 61, 154)'
    assert not page.errors


def test_country_roster_portraits_all_use_their_existing_map_palette(browser_page):
    page = browser_page
    result = page.evaluate('''() => {
      const sets=[
        ['Brazil',BRAZIL_CANDIDATES,brazilCandidatePhotoHtml,c=>BRAZIL_PARTY_COLORS[c.party]||BRAZIL_DEFAULT_PARTY_COLOR],
        ['Peru',PERU_CANDIDATES,peruCandidatePhotoHtml,c=>c.color||NO_RESULT_COLOR],
        ['Colombia',COLOMBIA_CANDIDATES,colombiaCandidatePhotoHtml,c=>c.color||NO_RESULT_COLOR],
        ['Portugal',PORTUGAL_CANDIDATES,portugalCandidatePhotoHtml,c=>c.color||NO_RESULT_COLOR],
        ['Costa Rica',COSTARICA_CANDIDATES,costaRicaCandidatePhotoHtml,c=>c.color||NO_RESULT_COLOR]];
      const checked=[],failures=[];
      for(const [country,roster,render,color] of sets){
        for(const [key,c] of Object.entries(roster)){
          const div=document.createElement('div');div.innerHTML=render(key);
          const img=div.querySelector('img.candidate-photo');
          const expected=d3.color(color(c)).formatRgb();
          if(!img||img.style.backgroundColor!==expected)failures.push({country,key,expected,actual:img?.style.backgroundColor});
          checked.push({country,key,independent:c.party==='Independent'});
        }
      }
      return {checked,failures};
    }''')
    assert result['failures'] == []
    assert {c['country'] for c in result['checked']} == {'Brazil', 'Peru', 'Colombia', 'Portugal', 'Costa Rica'}
    assert any(c['independent'] for c in result['checked'])
    assert not page.errors


def test_brazil_both_rounds_show_party_coloured_portraits(browser_page):
    page = browser_page
    page.evaluate('enterBrazilFromWorld()')
    page.locator('#brazil-office-toggle button[data-office="PRESIDENT"]').click()
    for round_ in ('ROUND1', 'ROUND2'):
        page.locator(f'#brazil-round-toggle button[data-round="{round_}"]').click()
        page.locator('#brazil-candidate-list img.candidate-photo').first.wait_for(state='visible')
        failures = page.evaluate('''() => [...document.querySelectorAll('#brazil-candidate-list img.candidate-photo')].flatMap(img=>{
          const c=Object.values(BRAZIL_CANDIDATES).find(c=>c.photo && img.getAttribute('src')===c.photo);
          if(!c)return [];
          const expected=d3.color(BRAZIL_PARTY_COLORS[c.party]||BRAZIL_DEFAULT_PARTY_COLOR).formatRgb();
          return getComputedStyle(img).backgroundColor===expected?[]:[{name:c.fullName,expected,actual:getComputedStyle(img).backgroundColor}];
        })''')
        assert failures == []
    assert page.locator('#brazil-candidate-list img[src$="lula_cut.png"]').count() == 1
    assert page.locator('#brazil-candidate-list img[src$="flavio_cut.png"]').count() == 1
    assert not page.errors


def test_brazil_unmatched_candidates_keep_the_maps_neutral_colour(browser_page):
    page = browser_page
    result = page.evaluate('''() => {
      const c={name:'Test unmatched candidate',party:'OTHER',votes:100,votePct:10};
      return [brazilResultRowHtml,brazilStateTooltipCandidateRowHtml,brazilStateCandidateRowHtml].map(render=>{
        const div=document.createElement('div');div.innerHTML=render(c);
        return div.querySelector('img.candidate-photo').style.backgroundColor;
      });
    }''')
    assert result == ['rgb(120, 120, 120)'] * 3
    assert not page.errors


def test_world_country_constituency_and_back_keep_fullscreen_and_live_nodes(browser_page):
    page = browser_page
    page.wait_for_function("worldLayer.selectAll('path').size()>150 && showingWorld", timeout=30000)
    page.evaluate('setWorldYear(2026)')  # the site opens on the current year; Denmark is a 2026 map
    page.wait_for_timeout(600)
    page.locator('#fullscreen-btn').click()
    page.wait_for_function('!!document.fullscreenElement')
    page.evaluate('window.navigationSvg=svg.node();window.navigationPen=document.getElementById("pen-canvas");window.motionCalls=[]')
    page.evaluate('''() => worldLayer.selectAll('path').filter(d=>d.id==='DNK').node()
      .dispatchEvent(new MouseEvent('click',{bubbles:true}))''')
    page.wait_for_function("activeCountryMap==='denmark' && denmarkLayer.selectAll('path').size()>0")
    page.wait_for_function("!document.querySelector('.map-view-ghost')", timeout=5000)  # the movement is over
    assert page.evaluate("motionCalls.some(c=>c.el.classList.contains('map-navigation-ghost') && c.frames.some(f=>String(f.transform).includes('translate(')))")
    assert page.locator('.map-navigation-ghost').count() == 0
    page.locator('#denmark-office-toggle button[data-office="HOUSE"]').click()
    page.wait_for_function("denmarkLayer.selectAll('path.denmark-district-path').size()>1")
    page.wait_for_timeout(450)
    # Denmark has inset maps: its default view IS the election map, so choosing the election moves and cross-fades nothing (only colours change).
    assert not page.evaluate("motionCalls.some(c=>c.el.dataset.navigation==='selectElection')")
    page.evaluate('window.motionCalls=[]')
    page.evaluate('''() => denmarkLayer.selectAll('path.denmark-district-path')
      .filter(d=>!DENMARK_OVERSEAS_TERRITORY_IDS.includes(d.id)).node()
      .dispatchEvent(new MouseEvent('click',{bubbles:true}))''')
    # The native zoom and its delayed detail entry are one presentation intent.
    page.wait_for_timeout(70)
    assert page.locator('.map-navigation-ghost').get_attribute('data-navigation') == 'zoomIntoDenmarkDistrict'
    assert page.evaluate('Number(getComputedStyle(svg.node()).opacity)===0')
    page.wait_for_function("denmarkView==='district-detail'", timeout=20000)
    page.wait_for_function("!document.querySelector('.map-view-ghost')", timeout=5000)  # the movement is over
    # One outgoing picture for the whole gesture (it is steered onto the new map once that is drawn, never started over).
    assert page.evaluate("new Set(motionCalls.filter(c=>c.el.classList.contains('map-navigation-ghost') && c.frames[0].transform).map(c=>c.el)).size===1")
    assert page.evaluate("motionCalls.filter(c=>c.el===svg.node()).every(c=>c.frames.every(f=>!f.transform))")
    page.evaluate('backToDenmarkDistrictMap()')
    page.wait_for_function("denmarkView==='districts' && denmarkLayer.selectAll('path').size()>1")
    page.wait_for_timeout(450)
    page.evaluate('backToWorldMap()')
    page.wait_for_function("showingWorld && worldLayer.style('display')!=='none'")
    page.wait_for_function("!document.querySelector('.map-view-ghost')", timeout=5000)  # the movement is over
    assert page.locator('.map-view-ghost').count() == 0
    assert page.evaluate('svg.node()===navigationSvg && document.getElementById("pen-canvas")===navigationPen && !!document.fullscreenElement')
    assert page.evaluate("motionCalls.filter(c=>c.options.fill==='forwards').every(c=>c.animation.playState==='idle')")
    assert page.locator('.map-navigation-mask').count() == 0
    assert not page.errors


def test_slow_country_geometry_keeps_source_until_destination_is_drawn(browser_page):
    page = browser_page
    page.wait_for_function("worldLayer.selectAll('path').size()>150 && showingWorld", timeout=30000)
    page.evaluate('setWorldYear(2027)')
    page.wait_for_timeout(500)
    page.evaluate('''() => {
      window.originalNavigationFetch=window.fetch;
      window.fetch=(...args)=>{
        const promise=originalNavigationFetch(...args);
        return String(args[0]).includes('italy_constituencies')
          ? new Promise((resolve,reject)=>setTimeout(()=>promise.then(resolve,reject),1000)) : promise;
      };
      enterItalyFromWorld();
    }''')
    page.wait_for_timeout(500)  # longer than the navigation animation itself
    assert page.locator('.map-navigation-ghost').count() == 1
    assert page.locator('#map .map-navigation-ghost').count() == 0
    assert page.evaluate('Number(getComputedStyle(svg.node()).opacity)===0')
    page.locator('.italy-layer path').first.wait_for(state='visible', timeout=20000)
    # An outline may precede its data. Wait for the complete handoff, with a
    # bound shorter than the eight-second failed-navigation cleanup.
    page.wait_for_function("!document.querySelector('.map-view-ghost')", timeout=4000)
    assert page.locator('.map-view-ghost').count() == 0
    assert page.evaluate("getComputedStyle(svg.node()).opacity==='1'")
    assert page.evaluate("motionCalls.filter(c=>c.el===svg.node() && c.options.duration===140).every(c=>c.frames.every(f=>!f.transform))")
    count = page.locator('.italy-layer path').count()
    page.locator('.italy-layer path').first.dispatch_event('click')
    # Italy has no connected child-results geometry: a leaf selection opens
    # its existing left card and preserves the national constituency map.
    page.locator('#italy-constituency-detail h4').wait_for()
    page.wait_for_timeout(450)
    assert page.locator('.map-view-ghost').count() == 0
    assert page.evaluate("italyView==='top'")
    assert page.locator('.italy-layer path').count() == count
    assert not page.errors


def test_navigation_reduced_motion_and_interruption_remove_all_ghosts(browser_page):
    page = browser_page
    page.wait_for_function("worldLayer.selectAll('path').size()>150 && showingWorld", timeout=30000)
    page.evaluate('setWorldYear(2026)')  # the site opens on the current year; Denmark is a 2026 map
    page.wait_for_timeout(600)
    page.evaluate('enterItalyFromWorld()')  # 2027-only entry is a no-op in 2026
    assert page.locator('.map-view-ghost').count() == 0
    assert page.evaluate('showingWorld')
    page.emulate_media(reduced_motion='reduce')
    page.evaluate('window.motionCalls=[];enterDenmarkFromWorld()')
    page.wait_for_function("activeCountryMap==='denmark' && denmarkLayer.selectAll('path').size()>0")
    assert page.locator('.map-view-ghost').count() == 0
    assert page.evaluate('motionCalls.length===0')
    page.emulate_media(reduced_motion='no-preference')
    page.evaluate('backToWorldMap()')
    page.wait_for_function("showingWorld && worldLayer.style('display')!=='none'")
    page.evaluate('enterDenmarkFromWorld()')
    page.wait_for_function("activeCountryMap==='denmark' && denmarkLayer.style('display')!=='none'")
    page.evaluate('backToWorldMap()')
    page.wait_for_function("!document.querySelector('.map-view-ghost')", timeout=5000)  # the movement is over
    assert page.locator('.map-view-ghost').count() == 0
    assert page.evaluate("showingWorld && worldLayer.style('display')!=='none'")
    assert page.evaluate("document.querySelectorAll('[id^=map-transition-]').length===0")
    assert not page.errors


def test_texas_early_vote_restores_statewide_parties_and_turnout_only_counties(browser_page):
    page = browser_page
    page.evaluate("enterEarlyVoteView('48','Texas')")
    page.wait_for_function("lastCountyGeojsonSummary && lastCountyGeojsonSummary.state==='TX'")
    page.wait_for_timeout(700)
    actual = page.evaluate('''() => {
      const summary=lastCountyGeojsonSummary;
      const county=lastCountyFeatures.find(f=>f.properties.name==='Harris');
      renderEarlyVoteAccounting(county.properties);
      return {summary,county:county.properties,card:earlyVoteAccountingEl.innerText,
        tooltip:earlyVoteTooltipHtml(county.properties),panel:raceSummaryEl.innerText,
        fill:earlyVoteColor(county),expected:earlyVoteNoPartyColor(earlyVoteNoPartyShare(county.properties))};
    }''')
    assert actual['summary']['county_party_profile'] is None
    assert actual['summary']['nbc']['party_estimated'] is True
    assert 'Statewide party estimates: NBC / TargetSmart' in actual['panel']
    for key in ('dem', 'rep'):
        assert f"{actual['summary']['nbc']['party_cast'][key]:,}" in actual['panel']
    assert f"{actual['summary']['nbc']['cast']:,}" in actual['panel']
    assert not actual['county']['has_data'] and 'party_profile' not in actual['county']
    assert 'Unknown' not in actual['card'] and 'Democratic' not in actual['card']
    assert f"{actual['county']['cast']['total']:,}" in actual['card']
    assert 'Early Vote' in actual['tooltip'] and actual['fill'] == actual['expected']
    # Other states still reject the statewide modeled-party display.
    html = page.evaluate('''summary => earlyVoteTrackerHtml({...summary,state:'GA',
      nbc:{...summary.nbc,party_estimated:false}} ,'Georgia')''', actual['summary'])
    assert 'Recorded party breakdown unavailable' in html
    assert not page.errors


def test_back_during_native_zoom_cancels_its_delayed_entry(browser_page):
    page = browser_page
    page.evaluate('enterDenmarkFromWorld()')
    page.wait_for_function("activeCountryMap==='denmark' && denmarkLayer.selectAll('path').size()>0")
    page.wait_for_timeout(500)
    page.locator('#denmark-office-toggle button[data-office="HOUSE"]').click()
    page.wait_for_function("denmarkLayer.selectAll('path.denmark-district-path').size()>1")
    page.wait_for_timeout(600)
    page.evaluate('''() => denmarkLayer.selectAll('path.denmark-district-path')
      .filter(d=>!DENMARK_OVERSEAS_TERRITORY_IDS.includes(d.id)).node()
      .dispatchEvent(new MouseEvent('click',{bubbles:true}))''')
    page.wait_for_timeout(60)
    assert page.locator('.map-navigation-ghost').get_attribute('data-navigation') == 'zoomIntoDenmarkDistrict'
    page.evaluate('backToWorldMap()')
    page.wait_for_timeout(900)
    assert page.evaluate("showingWorld && worldLayer.style('display')!=='none'")
    assert page.evaluate("getComputedStyle(svg.node()).opacity==='1'")
    assert page.locator('.map-view-ghost,.map-navigation-mask').count() == 0
    assert page.evaluate("motionCalls.filter(c=>c.options.fill==='forwards').every(c=>c.animation.playState==='idle')")
    assert not page.errors


def test_detail_outline_is_not_revealed_before_its_delayed_subdivisions(browser_page):
    page = browser_page
    page.evaluate('enterDenmarkFromWorld()')
    page.wait_for_function("activeCountryMap==='denmark' && denmarkLayer.selectAll('path').size()>0")
    page.wait_for_timeout(500)
    page.locator('#denmark-office-toggle button[data-office="HOUSE"]').click()
    page.wait_for_function("denmarkLayer.selectAll('path.denmark-district-path').size()>1")
    page.wait_for_timeout(600)
    page.evaluate('''() => {
      const original=window.fetch;
      window.fetch=(...args)=>{
        const promise=original(...args);
        return String(args[0]).includes('denmark_opstillingskredse.geojson')
          ? new Promise((resolve,reject)=>setTimeout(()=>promise.then(resolve,reject),1400)) : promise;
      };
      denmarkLayer.selectAll('path.denmark-district-path')
        .filter(d=>!DENMARK_OVERSEAS_TERRITORY_IDS.includes(d.id)).node()
        .dispatchEvent(new MouseEvent('click',{bubbles:true}));
    }''')
    page.wait_for_function("denmarkView==='district-detail'")
    page.wait_for_timeout(400)
    assert page.locator('.map-navigation-ghost').count() == 1
    assert page.evaluate('Number(getComputedStyle(svg.node()).opacity)===0')
    page.wait_for_function("denmarkOpstillingskredsLayer.selectAll('path').size()>0", timeout=15000)
    page.wait_for_function("!document.querySelector('.map-view-ghost,.map-navigation-mask')", timeout=2000)
    assert page.locator('.map-view-ghost,.map-navigation-mask').count() == 0
    assert page.evaluate("getComputedStyle(svg.node()).opacity==='1'")
    assert not page.errors


def test_wheel_and_zoom_buttons_interpolate_and_reset_cancels_pending_input(browser_page):
    page = browser_page
    page.wait_for_function("showingWorld && worldLayer.selectAll('path').size()>150")
    page.wait_for_timeout(400)
    initial = page.evaluate('''() => {
      resetZoom();const box=svg.node().getBoundingClientRect();
      svg.node().dispatchEvent(new WheelEvent('wheel',{deltaY:-200,deltaMode:0,
        clientX:box.left+box.width/2,clientY:box.top+box.height/2,bubbles:true,cancelable:true}));
      return d3.zoomTransform(svg.node()).k;
    }''')
    assert initial == 1
    page.wait_for_timeout(75)
    assert 1 < page.evaluate('d3.zoomTransform(svg.node()).k') < 2 ** .4
    page.wait_for_function('Math.abs(d3.zoomTransform(svg.node()).k-Math.pow(2,.4))<.0002')
    page.evaluate('zoomInBtn.click();zoomInBtn.click()')
    page.wait_for_function('Math.abs(d3.zoomTransform(svg.node()).k-Math.pow(2,.4)*1.3*1.3)<.0002')
    page.evaluate('smoothZoomBy(2);resetZoom()')
    page.wait_for_timeout(350)
    assert page.evaluate('d3.zoomTransform(svg.node()).k') == 1
    assert page.evaluate('smoothZoomFrame===null && smoothZoomTarget===null')
    assert not page.errors


def test_button_feedback_keeps_actions_and_reduced_motion(browser_page):
    page = browser_page
    page.wait_for_function("showingWorld && worldLayer.selectAll('path').size()>150")
    page.evaluate('window.motionCalls=[]')
    button = page.locator('#settings-btn')
    button.click()
    assert page.locator('#settings-dropdown').evaluate("el=>el.classList.contains('open')")
    assert page.evaluate("motionCalls.some(c=>c.el.id==='settings-btn' && c.frames.some(f=>f.scale))")
    page.wait_for_timeout(220)
    assert button.evaluate("el=>getComputedStyle(el).scale==='none' || getComputedStyle(el).scale==='1'")
    page.emulate_media(reduced_motion='reduce')
    page.evaluate('window.motionCalls=[];document.getElementById("settings-btn").click();resetZoom();smoothZoomBy(1.3)')
    assert page.evaluate('motionCalls.length===0')
    assert page.evaluate('d3.zoomTransform(svg.node()).k') == pytest.approx(1.3)
    assert page.evaluate('smoothZoomFrame===null')
    assert not page.errors
