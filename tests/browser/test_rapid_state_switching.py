# ruff: noqa: F811
"""A pending destination never exposes another state's controls or map."""
import json

from tests.browser.test_map_control_transitions import ROOT, browser_page, readonly_server  # noqa: F401

OUT = ROOT / 'output/audits/rapid_state_switching_2026-11-27'


def national(page, office='SENATE'):
    base = page.url.split('/state/')[0].split('?')[0].rstrip('/')
    page.goto(base + f'/?office={office}')
    # Chamber-count background requests are independent of state navigation.
    page.wait_for_function("mode==='national' && !showingWorld && nationalLayer.selectAll('path').size()>40", timeout=30000)


def test_state_entry_does_not_flash_unsupported_offices(browser_page):
    page = browser_page
    national(page, 'SENATE')
    page.evaluate("enterStateView('48','Texas','SENATE')")
    available = {r['office_type'] for r in page.request.get(
        page.url.split('/state/')[0] + '/api/state/51/races').json()}
    visible = page.evaluate('''() => {
      delete racesCache['51'];
      const original=window.fetch.bind(window);
      window.fetch=(...args)=>String(args[0])==='/api/state/51/races'
        ? new Promise(resolve=>{window.releaseStateRaces=()=>original(...args).then(resolve);}) : original(...args);
      window.pendingState=enterStateView('51','Virginia','SENATE');
      return [...document.querySelectorAll('#state-office-toggle button[data-office]')]
        .filter(b=>getComputedStyle(b).display!=='none' && getComputedStyle(b).visibility!=='hidden')
        .map(b=>b.dataset.office);
    }''')
    assert set(visible) <= available, {'visible': visible, 'available': sorted(available)}
    assert page.locator('#race-list li[data-race-id]').count() == 0
    page.evaluate('''async () => {releaseStateRaces();await pendingState;}''')
    assert page.evaluate("currentStateFips==='51'")
    assert not page.errors


def test_new_house_state_clears_the_previous_district_choices_immediately(browser_page):
    page = browser_page
    national(page, 'HOUSE')
    page.evaluate("enterHouseView('48','Texas')")
    assert page.locator('#district-list li[data-district-fips]').count() == 38
    choices = page.evaluate('''() => {
      enterHouseView('51','Virginia');
      return [...document.querySelectorAll('#district-list li[data-district-fips]')].map(n=>n.dataset.districtFips);
    }''')
    assert all(fips.startswith('51') for fips in choices), choices
    page.wait_for_function("houseView==='districts' && countyLayer.selectAll('path.district-path').size()===11")
    assert not page.errors


def test_old_alaska_turnout_cannot_redraw_after_state_navigation(browser_page):
    page = browser_page
    national(page, 'SENATE')
    paints = page.evaluate('''async () => {
      const original=window.fetch.bind(window);
      let release;
      window.fetch=(...args)=>String(args[0]).includes('/ak-district-turnout?')
        ? new Promise(resolve=>{release=()=>resolve(new Response(JSON.stringify({available:true,
          districts:{'0201':{expected_vote_counted_pct:100,ballots_counted:42,registered_voters:60,expected_votes:42}}}),
          {headers:{'Content-Type':'application/json'}}));}) : original(...args);
      mode='state';currentStateFips='02';selectedRaceId=987654;
      window.oldTurnoutPaints=0;
      attachAlaskaDistrictTurnout({features:[{properties:{fips:'0201'}}]},'02',987654,()=>oldTurnoutPaints++);
      await enterStateView('51','Virginia','SENATE');
      release();
      await new Promise(resolve=>setTimeout(resolve,100));
      return oldTurnoutPaints;
    }''')
    assert paints == 0
    assert not page.errors


def test_slow_initial_national_request_cannot_reopen_the_parent_map(browser_page):
    page=browser_page
    base=page.url.split('?')[0].rstrip('/')
    page.add_init_script('''{
      const original=window.fetch.bind(window);
      window.fetch=(...args)=>{
        const response=original(...args);
        return String(args[0])==='/api/states.geojson?office_type=HOUSE'
          ? new Promise(resolve=>{window.releaseStartupMap=()=>response.then(resolve);}) : response;
      };
    }''')
    page.goto(base+'/?office=HOUSE')
    page.wait_for_function("typeof releaseStartupMap==='function'")
    page.evaluate("enterStateView('51','Virginia','SENATE')")
    page.evaluate('''async () => {releaseStartupMap();await new Promise(resolve=>setTimeout(resolve,250));}''')
    assert page.evaluate("mode==='state' && currentStateFips==='51' && currentNationalOfficeType==='SENATE'")
    assert page.locator('#race-list li[data-race-id]').count()>0
    assert not page.errors


def test_cached_house_district_is_usable_within_one_second(browser_page):
    page = browser_page
    national(page, 'HOUSE')
    page.evaluate("enterHouseView('48','Texas')")
    page.evaluate("showDistrictCounties('48','4809','District 9',false,null)")
    page.wait_for_function("selectedRaceId && raceSummaryEl.dataset.resultRace===String(selectedRaceId) && currentCityMarkers.length===5")
    page.evaluate('backToDistrictList()')
    page.wait_for_function("!document.querySelector('.map-navigation-ghost')")
    page.evaluate('window.motionCalls=[]')
    page.evaluate("window.districtClickAt=performance.now();showDistrictCounties('48','4809','District 9',false,null)")
    page.wait_for_function("selectedRaceId && raceSummaryEl.dataset.resultRace===String(selectedRaceId) && countyLayer.attr('data-result-race')===String(selectedRaceId) && !document.querySelector('.map-navigation-ghost') && getComputedStyle(countyLayer.node()).opacity==='1'")
    elapsed = page.evaluate('performance.now()-districtClickAt')
    assert page.evaluate("motionCalls.some(c=>c.el.classList.contains('map-navigation-ghost'))")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'cached_house_latency.json').write_text(json.dumps({'milliseconds': elapsed}, indent=2))
    assert elapsed <= 1000, elapsed
    assert not page.errors
