"""Regression checks for stale views, optional-data latency and clipped hover cards.

Run with ELECTION_TEST_SERVER_URL pointed at a no-lifespan audit server.
"""
import pytest
from playwright.sync_api import sync_playwright
from conftest import CHROME


@pytest.fixture(scope='module')
def audit_browser():
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=str(CHROME))
        yield browser
        browser.close()


@pytest.fixture
def audit_page(audit_browser, server):
    page = audit_browser.new_page(viewport={'width': 1440, 'height': 1000})
    page.errors = []
    page.on('pageerror', lambda error: page.errors.append(str(error)))
    page.goto(server)
    page.wait_for_function('typeof enterNepalFromWorld==="function" && showingWorld', timeout=60000)
    page.wait_for_function('document.querySelector(".world-layer path")')
    yield page
    assert not page.errors
    page.close()


def test_direct_country_entry_clears_previous_map_and_sidebar(audit_page):
    page = audit_page
    page.evaluate('enterNzFromWorld()')
    page.locator('.nz-layer path').first.wait_for(state='visible')
    page.evaluate('enterNepalFromWorld()')
    page.locator('.nepal-layer path').first.wait_for(state='visible')
    page.wait_for_timeout(700)
    assert page.evaluate('activeCountryMap') == 'nepal'
    assert page.locator('#app-layout').evaluate('(el)=>!el.classList.contains("nz-mode")')
    assert not page.locator('.nz-layer').is_visible()
    assert not page.locator('#nz-topbar-label').is_visible()


@pytest.mark.parametrize('destination', ['world', 'nepal'])
def test_late_canada_geometry_cannot_reopen_departed_map(audit_page, destination):
    page = audit_page
    held = []
    page.route('**/canada_provinces.geojson*', lambda route: held.append(route))
    page.evaluate('''() => {window.canadaRendered=false;const original=renderCanadaProvinces;renderCanadaProvinces=(...args)=>{window.canadaRendered=true;return original(...args)};}''')
    page.evaluate('enterCanadaFromWorld()')
    page.wait_for_timeout(200)
    page.evaluate('backToWorldMap()' if destination == 'world' else 'enterNepalFromWorld()')
    page.wait_for_timeout(300)
    assert held
    for route in held:
        route.continue_()
    page.wait_for_function('window.canadaRendered', timeout=60000)
    assert page.evaluate('canadaLayer.style("display")') == 'none'


def test_slow_optional_places_do_not_hide_ready_state_map(audit_page):
    page = audit_page
    page.evaluate('currentNationalOfficeType="GOVERNOR";enterUnitedStatesFromWorld()')
    page.locator('.national-layer path').first.wait_for(state='visible')
    page.wait_for_timeout(600)
    page.route('**/places?*', lambda route: route.fulfill(json=[]))
    # Hold the helper itself, including the case where its underlying data is cached.
    page.evaluate('fetchStatePlaces=()=>new Promise(resolve=>{window.releasePlaces=resolve});enterStateView("48","Texas","GOVERNOR")')
    page.wait_for_function('mode==="state" && !!document.querySelector(".county-layer path") && Number(document.querySelector(".county-layer").getAttribute("opacity"))===1', timeout=45000)
    try:
        page.wait_for_function('!document.querySelector(".map-navigation-ghost")', timeout=2500)
    finally:
        page.evaluate('window.releasePlaces?.([])')


def test_old_city_response_cannot_overwrite_new_state(audit_page):
    page = audit_page
    actual = page.evaluate('''async () => {
      mode="state";showingWorld=false;currentStateFips="48";
      const releases={};fetchStatePlaces=fips=>new Promise(resolve=>releases[fips]=resolve);
      const old=loadCities("48",d3.geoMercator());
      currentStateFips="20";
      const next=loadCities("20",d3.geoMercator());
      releases["20"]([{name:"CURRENT",lat:39,lon:-98,population:1000}]);await next;
      releases["48"]([{name:"STALE",lat:31,lon:-100,population:1000}]);await old;
      return currentCityMarkers.map(p=>p.name);
    }''')
    assert actual == ['CURRENT']


def test_hover_card_stays_inside_viewport(audit_page):
    page = audit_page
    page.evaluate('''() => {
      tooltip.style.display="block";tooltip.style.left=(innerWidth-20)+"px";tooltip.style.top=(innerHeight-20)+"px";
      tooltip.innerHTML="<strong>County results</strong><br>A long candidate name: 51%<br>Another candidate: 49%";
    }''')
    page.wait_for_timeout(100)
    rect = page.locator('.map-tooltip').bounding_box()
    assert rect['x'] >= 0 and rect['y'] >= 0
    assert rect['x']+rect['width'] <= 1440
    assert rect['y']+rect['height'] <= 1000


def test_national_bar_layout_settles_on_tall_viewport(audit_page):
    page = audit_page
    page.set_viewport_size({'width': 1800, 'height': 2400})
    page.evaluate('''window.drawCount=0;const old=renderNational;renderNational=function(...args){drawCount++;return old(...args)};enterUnitedStatesFromWorld();''')
    page.locator('.national-layer path').first.wait_for(state='visible')
    page.wait_for_timeout(2200)
    before = page.evaluate('drawCount')
    page.wait_for_timeout(700)
    assert page.evaluate('drawCount')-before <= 2


def test_old_national_office_response_cannot_replace_new_office(audit_page):
    page = audit_page
    result = page.evaluate('''async () => {
      await fetchNationalGeojson("SENATE");
      const original=window.fetch;const release={};
      for(const key of Object.keys(nationalGeojsonCache))delete nationalGeojsonCache[key];
      window.fetch=(url,...args)=>String(url).startsWith('/api/states.geojson')
        ?new Promise(resolve=>release[String(url).split('office_type=')[1]]=data=>resolve(new Response(JSON.stringify(data)))):original(url,...args);
      currentNationalOfficeType="SENATE";const old=fetchNationalGeojson();
      currentNationalOfficeType="GOVERNOR";const next=fetchNationalGeojson();
      release.GOVERNOR({type:"FeatureCollection",features:[],office:"GOVERNOR"});await next;
      release.SENATE({type:"FeatureCollection",features:[],office:"SENATE"});await old;
      window.fetch=original;return {current:nationalGeojson.office,cached:nationalGeojsonCache.SENATE.office};
    }''')
    assert result == {'current': 'GOVERNOR', 'cached': 'SENATE'}


def test_old_district_timezone_response_cannot_replace_new_district(audit_page):
    result = audit_page.evaluate('''async () => {
      mode="state";showingWorld=false;currentStateFips="48";currentDistrictFips="4801";
      const releases={};window.paintedZones=[];
      fetchDistrictTimezoneBoundary=(fips,district)=>new Promise(resolve=>releases[district]=resolve);
      renderTimezoneBoundary=data=>paintedZones.push(data.owner);
      loadDistrictTimezoneBoundary("48","4801",d3.geoMercator());
      currentDistrictFips="4802";loadDistrictTimezoneBoundary("48","4802",d3.geoMercator());
      releases['4802']({owner:'CURRENT'});await Promise.resolve();
      releases['4801']({owner:'STALE'});await Promise.resolve();
      return paintedZones;
    }''')
    assert result == ['CURRENT']


def test_photo_cache_tracks_replaced_results_and_party_colours(audit_page):
    result = audit_page.evaluate('''() => {
      const row=document.createElement('div');row.className='candidate-row';
      row.innerHTML='<span><img class="candidate-photo" src="/first.svg" style="background:blue">Audit Candidate (AC)</span>';
      document.body.append(row);
      tooltip.innerHTML='<div class="tooltip-candidate">Audit Candidate 51%</div>';
      const first=tooltip.querySelector('img').getAttribute('src');
      row.querySelector('img').setAttribute('src','/replacement.svg');row.querySelector('img').style.background='red';
      tooltip.innerHTML='<div class="tooltip-candidate">Audit Candidate 51%</div>';
      const next=tooltip.querySelector('img');
      const result={first,src:next.getAttribute('src'),color:next.style.background};row.remove();return result;
    }''')
    assert result == {'first': '/first.svg', 'src': '/replacement.svg', 'color': 'red'}


def test_pending_state_entry_cannot_hide_the_national_map_after_leaving(audit_page):
    page = audit_page
    page.evaluate('currentNationalOfficeType="GOVERNOR";enterUnitedStatesFromWorld()')
    page.locator('.national-layer path').first.wait_for(state='visible')
    result = page.evaluate('''async () => {
      const oldCounties=loadCounties,oldRaces=loadRaces;let release;
      loadCounties=()=>new Promise(resolve=>release=resolve);loadRaces=()=>Promise.resolve([]);
      const pending=enterStateView('48','Texas','GOVERNOR');
      loadCounties=oldCounties;loadRaces=oldRaces;
      enterUnitedStatesFromWorld();release({type:'FeatureCollection',features:[]});await pending;
      return nationalLayer.style('display');
    }''')
    assert result != 'none'


def test_ready_counties_do_not_wait_for_a_slow_race_list(audit_page):
    page = audit_page
    page.evaluate('currentNationalOfficeType="GOVERNOR";enterUnitedStatesFromWorld()')
    page.locator('.national-layer path').first.wait_for(state='visible')
    page.wait_for_timeout(400)
    page.evaluate('() => {fetchAndCacheRaces=()=>new Promise(resolve=>window.releaseRaces=resolve);enterStateView("48","Texas","GOVERNOR");}')
    try:
        page.wait_for_function('document.querySelector(".county-layer path") && Number(countyLayer.attr("opacity"))===1 && !document.querySelector(".map-navigation-ghost")', timeout=10000)
    finally:
        page.evaluate('window.releaseRaces?.([])')


def test_projection_reuse_keeps_resized_paths_and_new_shading_correct(audit_page):
    page = audit_page
    page.evaluate('enterUnitedStatesFromWorld()')
    page.locator('.national-layer path').first.wait_for(state='visible')
    page.wait_for_timeout(500)
    page.evaluate('renderNational();renderNational()')
    page.set_viewport_size({'width':1024,'height':768})
    page.wait_for_timeout(600)
    assert page.evaluate('''() => {
      renderNational();const {width,height}=dims();const pad=Math.min(width,height)*MAP_PADDING_RATIO;
      const top=Math.max(pad,chamberBalanceBarReservedTopPad(CHAMBER_BALANCE_CONFIGS.SENATE));
      const expected=d3.geoPath(geoMercatorUsa().fitExtent([[pad,top],[width-pad,height-pad]],nationalGeojson));
      return nationalLayer.selectAll('path').nodes().every(node=>node.getAttribute('d')===expected(node.__data__) && node.getAttribute('fill')===String(statusColor(node.__data__)));
    }''')


def test_grading_search_cannot_repaint_an_older_json_response(audit_page, server):
    page = audit_page
    page.goto(server+'/polls/grading')
    page.evaluate('''() => {
      window.suggestionBodies={};const original=fetch;
      window.fetch=(url,...args)=>String(url).includes('/api/poll-grading-suggest?')
        ?Promise.resolve({ok:true,json:()=>new Promise(resolve=>suggestionBodies[new URL(url,location).searchParams.get('q')]=resolve)})
        :original(url,...args);
    }''')
    page.locator('#pg-q').fill('ma')
    page.wait_for_function('typeof suggestionBodies.ma==="function"')
    page.locator('#pg-q').fill('mar')
    page.wait_for_function('typeof suggestionBodies.mar==="function"')
    page.evaluate('suggestionBodies.mar({matches:[{id:"marist",name:"Marist College"}]})')
    page.wait_for_selector('#pg-suggest li')
    page.evaluate('suggestionBodies.ma({matches:[{id:"magellan",name:"Magellan Strategies"}]})')
    page.wait_for_timeout(150)
    assert page.locator('#pg-suggest li').all_text_contents() == ['Marist College']
    page.locator('#pg-q').fill('other')
    assert page.locator('#pg-suggest li').count() == 0
