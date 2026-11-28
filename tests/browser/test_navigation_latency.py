# ruff: noqa: F811
"""Usable boundaries do not wait for unrelated results; old requests cannot undo Back."""
from tests.browser.test_map_control_transitions import browser_page, readonly_server  # noqa: F401


def test_house_preview_is_interactive_and_late_statuses_do_not_replace_detail(browser_page, readonly_server):
    page = browser_page
    page.goto(readonly_server + '/?office=HOUSE')
    page.wait_for_function('mode==="national" && nationalLayer.selectAll("path").size()>40')
    page.evaluate('''() => {
      const original=window.fetch;
      window.fetch=(...args)=>original(...args).then(response=>String(args[0]).includes('/districts/statuses.json')
        ? new Promise(resolve=>{window.releaseHouseStatuses=()=>resolve(response);}) : response);
      window.enterHouseWork=enterHouseView('48','Texas');
    }''')
    page.wait_for_function('houseView==="districts" && countyLayer.selectAll("path.district-path").size()===38 && !document.querySelector(".map-navigation-ghost")')
    assert page.evaluate('countyLayer.selectAll("path.district-path").data().every(d=>!d.properties.election_result)')
    page.evaluate('''() => countyLayer.select('path.district-path').node().dispatchEvent(new MouseEvent('click',{bubbles:true}))''')
    page.wait_for_function('houseView==="district-counties" && currentDistrictFips')
    district = page.evaluate('currentDistrictFips')
    page.wait_for_function('typeof releaseHouseStatuses==="function"')
    page.evaluate('''async () => {releaseHouseStatuses();await enterHouseWork;}''')
    assert page.evaluate('houseView') == 'district-counties'
    assert page.evaluate('currentDistrictFips') == district
    assert not page.errors


def test_back_cancels_inward_zoom_and_restores_national_without_results(browser_page, readonly_server):
    page = browser_page
    page.goto(readonly_server + '/?office=SENATE')
    page.wait_for_function('mode==="national" && nationalLayer.selectAll("path").size()>40')
    page.evaluate('''() => {zoomIntoState('48','Texas');zoomOutToNational();}''')
    page.wait_for_timeout(500)
    assert page.evaluate('mode==="national" && !currentStateFips')
    page.evaluate('''() => enterStateView('48','Texas','SENATE')''')
    page.wait_for_function('countyLayer.selectAll("path").size()>100 && Number(countyLayer.attr("opacity"))===1')
    page.evaluate('''() => {
      delete nationalGeojsonCache.SENATE;
      const original=window.fetch;
      window.fetch=(...args)=>String(args[0]).includes('/api/states.geojson')
        ? new Promise(()=>{}) : original(...args);
      zoomOutToNational();
    }''')
    page.wait_for_function('!document.querySelector(".map-navigation-ghost") && getComputedStyle(svg.node()).opacity==="1"')
    assert page.evaluate('mode==="national" && nationalLayer.style("display")!=="none" && countyLayer.style("display")==="none"')
    assert not page.errors


def test_missing_prepared_asset_uses_existing_api(browser_page, readonly_server):
    page = browser_page
    page.goto(readonly_server + '/?office=HOUSE')
    page.wait_for_function('typeof fetchHouseGeometry==="function"')
    page.evaluate('''async () => {
      await warmNavigationOffice('HOUSE');
      delete navigationBundleCache.house;
      delete navigationGeometryCache['house:24'];
      const original=window.fetch;
      window.fetch=(...args)=>(String(args[0]).includes('/navigation/house_24.') || String(args[0]).includes('/navigation/house_bundle.'))
        ? Promise.resolve(new Response('',{status:404})) : original(...args);
    }''')
    count = page.evaluate('''async () => (await fetchHouseGeometry('24','HOUSE')).features.length''')
    assert count == 8
    assert page.evaluate('performance.getEntriesByType("resource").some(r=>r.name.includes("/24/districts/geometry.geojson"))')
    assert not page.errors
