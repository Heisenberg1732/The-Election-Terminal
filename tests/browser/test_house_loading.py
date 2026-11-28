"""Real House rendering, compact geometry and late-response navigation safety."""
import json

from tests.browser.test_map_control_transitions import ROOT, browser_page, readonly_server  # noqa: F401


def test_house_overview_and_rapid_state_switch(request):
    page = request.getfixturevalue("browser_page")
    page.goto(page.url.rstrip("/") + "/?office=HOUSE")
    page.wait_for_function("mode==='national' && !showingWorld && nationalLayer.selectAll('path').size()>40", timeout=60000)
    result = page.evaluate('''async () => {
      const before=performance.now();
      await enterHouseView('48','Texas');
      return {ms:performance.now()-before, count:countyLayer.selectAll('path.district-path').size(),
        urls:performance.getEntriesByType('resource').map(r=>r.name).filter(n=>n.includes('/48/districts/geometry') || n.includes('/navigation/house_48.') || n.includes('/navigation/house_bundle.')),
        requests:performance.getEntriesByType('resource').filter(r=>r.name.includes('/48/')).map(r=>({url:r.name,ms:r.duration,bytes:r.decodedBodySize}))};
    }''')
    assert result["count"] == 38
    assert result["urls"] and all("overview=true" in url or '/navigation/house_48.' in url or '/navigation/house_bundle.' in url for url in result["urls"])
    page.wait_for_function("document.querySelectorAll('.map-view-ghost,.map-navigation-mask').length===0", timeout=15000)
    assert page.evaluate("getComputedStyle(svg.node()).opacity==='1'")
    out = ROOT / "output/audits/house_loading"
    out.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(out / "texas_overview.png"))
    # Delay the old state's response while another state finishes loading.
    page.evaluate('''async () => {
      const original=window.fetch;
      window.fetch=(...args)=>original(...args).then(response=>(String(args[0]).includes('/06/districts/statuses') || String(args[0]).includes('/navigation/house_06.'))
        ? new Promise(resolve=>setTimeout(()=>resolve(response),1500)) : response);
      try {
        const old=enterHouseView('06','California');
        await enterHouseView('36','New York');
        await old;
      } finally {window.fetch=original;}
    }''')
    assert page.evaluate("currentStateFips==='36' && houseView==='districts'")
    assert page.evaluate("countyLayer.selectAll('path.district-path').data().every(d=>d.properties.fips.startsWith('36'))")
    assert page.locator("#district-list li").count() == 26
    assert not page.errors
    (out / "browser_check.json").write_text(json.dumps(result, indent=2), encoding="utf-8")

    # The existing yellow banner must appear for the newly flagged Senate race.
    # Supply the flag in this browser only: the live polling-derived designation
    # changes over time and is not a stable fixture for a rendering regression.
    def key_race_response(route):
        response = route.fetch()
        data = response.json()
        if isinstance(data, list):
            for race in data:
                race['is_key_race'] = True
        elif 'features' in data:
            for feature in data['features']:
                if feature['properties']['fips'] == '22':
                    feature['properties']['is_key_race'] = True
        elif 'statuses' in data and '22' in data['statuses']:
            data['statuses']['22']['is_key_race'] = True
        route.fulfill(response=response, json=data)
    page.route('**/api/states.geojson?office_type=SENATE', key_race_response)
    page.route('**/api/states/statuses.json?office_type=SENATE', key_race_response)
    page.route('**/api/state/22/races', key_race_response)
    page.goto(page.url.split('/state/')[0] + '/?office=SENATE')
    page.wait_for_function("mode==='national' && !showingWorld && nationalLayer.selectAll('path').size()>40", timeout=60000)
    assert page.evaluate("nationalGeojson.features.find(f=>f.properties.fips==='22').properties.is_key_race")
    page.evaluate("enterStateView('22','Louisiana','SENATE')")
    page.locator('#topbar-key-race-badge').wait_for(state='visible', timeout=30000)
    assert 'KEY RACE' in page.locator('#topbar-key-race-badge').inner_text()
    page.wait_for_function("document.querySelectorAll('.map-view-ghost,.map-navigation-mask').length===0 && countyLayer.selectAll('path').size()>0", timeout=30000)
    page.screenshot(path=str(out / 'senate_key_banner.png'))
    assert not page.errors
