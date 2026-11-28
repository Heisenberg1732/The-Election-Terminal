"""Delayed real requests cannot carry old cities, districts or race cards forward."""
import json
from tests.browser.test_map_control_transitions import ROOT, browser_page, readonly_server  # noqa: F401
from tests.browser.test_us_chamber_house_navigation import national

OUT = ROOT / 'output/audits/us_navigation_regressions_2026-11-25'


def test_house_cities_are_visible_and_leaving_house_loads_statewide_results(browser_page):
    page = browser_page
    national(page, 'HOUSE')
    page.evaluate("enterHouseView('48','Texas')")
    page.wait_for_function("houseView==='districts' && document.querySelectorAll('.map-navigation-ghost').length===0", timeout=30000)
    assert page.evaluate("getComputedStyle(countyLayer.node()).pointerEvents!=='none'")
    target = page.evaluate('''() => {
      const node=countyLayer.selectAll('path.district-path').nodes().find(n=>n.__data__.properties.fips==='4809');
      const b=node.getBBox();
      for(let row=1;row<20;row++) for(let col=1;col<20;col++) {
        const p=new DOMPoint(b.x+b.width*col/20,b.y+b.height*row/20);
        if(node.isPointInFill(p)){const q=p.matrixTransform(node.getScreenCTM());return {x:q.x,y:q.y};}
      }
      throw new Error('No interior district point');
    }''')
    page.mouse.click(target['x'], target['y'])
    page.wait_for_function("selectedRaceId && raceSummaryEl.dataset.resultRace===String(selectedRaceId) && currentCityMarkers.length===5", timeout=60000)
    visible = page.evaluate('''() => ({district:currentDistrictFips,opacity:Number(getComputedStyle(citiesLayer.node()).opacity), names:currentCityMarkers.map(p=>p.name),
      shown:citiesLayer.selectAll('.city-marker').nodes().filter(node=>getComputedStyle(node).display!=='none' && node.getBoundingClientRect().width>0).length})''')
    assert visible['district'] == '4809' and visible['opacity'] == 1 and visible['shown'] == 5, visible
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'visible_house_cities.json').write_text(json.dumps(visible, indent=2))
    page.screenshot(path=str(OUT / 'texas_house_visible_cities.png'))
    page.evaluate('''() => {
      window.originalFetch=window.fetch;
      window.fetch=(...args)=>originalFetch(...args).then(response=>String(args[0]).includes('/api/state/26/places')
        ? new Promise(resolve=>setTimeout(()=>resolve(response),1200)) : response);
      enterStateView('26','Michigan','SENATE');
    }''')
    assert page.evaluate("currentDistrictFips===null && houseView===null && currentCityMarkers.length===0 && citiesLayer.selectAll('*').size()===0")
    assert page.locator('.map-navigation-ghost .cities-layer').count() == 0
    page.locator('#race-list li[data-race-id]').first.wait_for(state='visible', timeout=30000)
    page.locator('#race-list li[data-race-id]').first.click()
    page.wait_for_function("raceSummaryEl.dataset.resultRace===String(selectedRaceId) && countyLayer.attr('data-result-race')===String(selectedRaceId)", timeout=60000)
    page.wait_for_function("currentCityMarkers.length && currentCityMarkers.every(p=>p.fips.startsWith('26'))", timeout=30000)
    page.wait_for_function("getComputedStyle(countyLayer.node()).opacity==='1' && getComputedStyle(citiesLayer.node()).opacity==='1'", timeout=10000)
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / 'michigan_after_texas_house.png'))
    assert not page.errors


def test_old_statewide_responses_do_not_replace_house_cards_and_fallback_is_visible(browser_page):
    page = browser_page
    national(page, 'GOVERNOR')
    page.evaluate('''async () => {
      const original=window.fetch;
      window.fetch=(...args)=>original(...args).then(response=>String(args[0])==='/api/state/48/races'
        || String(args[0]).includes('/api/state/48/counties.geojson')
        ? new Promise(resolve=>setTimeout(()=>resolve(response),1200)) : response);
      try {
        const statewide=enterStateView('48','Texas','GOVERNOR');
        await enterHouseView('48','Texas');
        await statewide;
      } finally {window.fetch=original;}
    }''')
    assert page.evaluate("houseView==='districts' && currentNationalOfficeType==='HOUSE'")
    assert page.locator('#district-list li').count() == 38
    assert page.locator('#house-sidebar').is_visible()
    assert page.evaluate("countyLayer.selectAll('path.district-path').size()===38")
    # California's regular Senate seat is not up this year; its fallback to
    # Governor must reveal geometry and keep navigation/result state aligned.
    page.evaluate("enterStateView('06','California','SENATE')")
    page.locator('#race-list li[data-race-id]').first.wait_for(state='visible', timeout=30000)
    page.wait_for_function("countyLayer.selectAll('path.county-path').size()>40 && getComputedStyle(countyLayer.node()).opacity==='1'", timeout=30000)
    assert page.evaluate("currentOfficeType===currentNationalOfficeType && currentDistrictFips===null")
    assert not page.errors


def test_delayed_house_deep_link_cannot_take_over_a_newer_state(browser_page):
    page = browser_page
    national(page, 'SENATE')
    races = page.request.get(page.url.split('/?')[0] + '/api/state/48/district/4809/races?office_type=HOUSE').json()
    race = next(r['id'] for r in races if r['election_type'] == 'GENERAL' and not r['is_runoff'])
    page.evaluate('''async race => {
      const original=window.fetch;
      window.fetch=(...args)=>original(...args).then(response=>String(args[0])==='/api/state/48/races'
        ? new Promise(resolve=>setTimeout(()=>resolve(response),1500)) : response);
      try {
        const old=enterStateWithRaceSelected('48','Texas',race);
        await enterStateView('26','Michigan','SENATE');
        await old;
      } finally {window.fetch=original;}
    }''', race)
    assert page.evaluate("currentStateFips==='26' && currentDistrictFips===null && currentNationalOfficeType==='SENATE'")
    assert page.locator('#race-list li[data-race-id]').count() > 0
    assert not page.errors


def test_governor_switch_reuses_geometry_animates_and_keeps_governor_bar_absent(browser_page):
    page = browser_page
    national(page, 'GOVERNOR')
    assert not page.locator('#us-chamber-balance-dock').is_visible()
    page.evaluate('''() => {
      window.savedNationalGeometry=nationalGeojson.features.map(f=>f.geometry);
      window.motionCalls=[];
      delete nationalGeojsonCache.SENATE;
      document.querySelector('#national-office-toggle [data-office="SENATE"]').click();
    }''')
    page.wait_for_function("nationalLayer.attr('data-office')==='SENATE' && nationalGeojson.features.every((f,i)=>f.geometry===savedNationalGeometry[i])", timeout=30000)
    page.wait_for_function("document.querySelectorAll('.map-navigation-mask,.map-navigation-ghost').length===0", timeout=10000)
    assert page.locator('#us-senate-balance-bar').is_visible()
    assert page.evaluate("motionCalls.some(c=>c.frames.some(frame=>frame.opacity===0))")
    assert page.evaluate("performance.getEntriesByType('resource').some(r=>r.name.includes('/api/states/statuses.json?office_type=SENATE'))")
    assert not page.evaluate("performance.getEntriesByType('resource').some(r=>r.name.includes('/api/states.geojson?office_type=SENATE'))")
    page.evaluate("document.querySelector('#national-office-toggle [data-office=\"GOVERNOR\"]').click()")
    page.wait_for_function("nationalLayer.attr('data-office')==='GOVERNOR' && document.querySelectorAll('.map-navigation-mask,.map-navigation-ghost').length===0", timeout=10000)
    assert not page.locator('#us-chamber-balance-dock').is_visible()
    page.evaluate("document.querySelector('#national-office-toggle [data-office=\"HOUSE\"]').click()")
    page.wait_for_function("nationalLayer.attr('data-office')==='HOUSE' && document.querySelectorAll('.map-navigation-mask,.map-navigation-ghost').length===0", timeout=30000)
    assert page.locator('#us-house-balance-bar').is_visible()
    assert not page.errors


def test_failed_house_list_can_retry_and_explicit_primary_link_stays_primary(browser_page):
    page = browser_page
    national(page, 'HOUSE')
    page.route('**/api/state/48/district/4809/races?office_type=HOUSE',
               lambda route: route.fulfill(status=503, json={'detail': 'temporary test outage'}), times=1)
    page.evaluate("async () => {await enterHouseView('48','Texas'); await showDistrictCounties('48','4809','District 9',false,null);}")
    page.locator('#district-list button').filter(has_text='Retry loading elections').click()
    page.wait_for_function("selectedRaceId && raceSummaryEl.dataset.resultRace===String(selectedRaceId)", timeout=60000)
    primary = page.evaluate("districtRacesCache['48:4809:HOUSE'].find(r=>r.election_type==='PRIMARY').id")
    page.evaluate("race=>enterStateWithRaceSelected('48','Texas',race)", primary)
    page.wait_for_function("race=>selectedRaceId===race && selectedRaceElectionType==='PRIMARY' && raceSummaryEl.dataset.resultRace===String(race)", arg=primary, timeout=60000)
    assert page.locator('#district-list li.selected').get_attribute('data-race-id') == str(primary)
    assert not page.errors
