"""Real data navigation with delayed requests; no production results are changed."""
import json

from tests.browser.test_map_control_transitions import ROOT, browser_page, readonly_server  # noqa: F401

OUT = ROOT / "output/audits/us_ui_and_municipal_2026-11-24"


def national(page, office="SENATE"):
    base = page.url.split("/state/")[0].split("?")[0].rstrip("/")
    page.goto(base + f"/?office={office}")
    page.wait_for_function("mode==='national' && !showingWorld && nationalLayer.selectAll('path').size()>40", timeout=60000)
    page.wait_for_function("Object.values(CHAMBER_BALANCE_CONFIGS).every(c=>c.cache && c.lastCounts)", timeout=60000)


def test_chambers_crossfade_return_without_waiting_and_do_not_overlap(browser_page):
    page = browser_page
    national(page)
    page.wait_for_timeout(250)
    page.locator('#nav-dropdown-election .nav-dropdown-trigger').click()
    fading = page.evaluate('''async () => {
      document.querySelector('#national-office-toggle [data-office="HOUSE"]').click();
      await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
      // Inspect the real CSS transitions at their midpoint, independently of
      // headless frame scheduling while geometry requests complete.
      const transitions=[usSenateBalanceBarEl,usHouseBalanceBarEl].flatMap(el=>el.getAnimations())
        .filter(animation=>animation.transitionProperty==='opacity');
      transitions.forEach(animation=>{animation.pause();animation.currentTime=90;});
      const result=[usSenateBalanceBarEl,usHouseBalanceBarEl].map(el=>({opacity:Number(getComputedStyle(el).opacity),
        transition:getComputedStyle(el).transition, animations:el.getAnimations().length}));
      transitions.forEach(animation=>animation.play());
      return result;
    }''')
    assert all(0 < item['opacity'] < 1 for item in fading), fading
    page.wait_for_timeout(250)
    assert page.locator('#us-house-balance-bar').is_visible()
    assert page.evaluate("getComputedStyle(usHouseBalanceBarEl).opacity==='1'")
    page.evaluate('''() => {
      document.querySelector('#national-office-toggle [data-office="SENATE"]').click();
      document.querySelector('#national-office-toggle [data-office="HOUSE"]').click();
    }''')
    page.wait_for_timeout(250)
    assert page.evaluate("getComputedStyle(usHouseBalanceBarEl).opacity==='1' && getComputedStyle(usSenateBalanceBarEl).opacity==='0'")
    for width, height in [(1440, 1000), (1024, 768)]:
        page.set_viewport_size(dict(width=width, height=height))
        page.evaluate("renderNational()")
        page.wait_for_timeout(300)
        bounds = page.evaluate('''() => {
          const map=nationalLayer.node().getBoundingClientRect(), bar=usHouseBalanceBarEl.getBoundingClientRect(),
                key=document.getElementById('national-legend-panel').getBoundingClientRect();
          const {width,height}=dims(), pad=Math.min(width,height)*MAP_PADDING_RATIO;
          const top=Math.max(pad,chamberBalanceBarReservedTopPad(CHAMBER_BALANCE_CONFIGS.HOUSE));
          const originalPath=d3.geoPath(fitClearOfControls(geoMercatorUsa(),[[pad,top],[width-pad,height-pad]],nationalGeojson));      // the fit that keeps the zoom buttons and keys off the country
          const nodes=nationalLayer.selectAll('path.state-path:not(.dc-inset-path)').nodes();
          return {map:{top:map.top,right:map.right},bar:{bottom:bar.bottom},key:{left:key.left,top:key.top,bottom:key.bottom},
            originalProjection:nodes.every(node=>node.getAttribute('d')===originalPath(node.__data__)),
            overlaps:nodes.filter(node=>{const r=node.getBoundingClientRect();return r.width && r.height && key.left<r.right && key.right>r.left && key.top<r.bottom && key.bottom>r.top;}).length};
        }''')
        assert bounds['map']['top'] >= bounds['bar']['bottom'], bounds
        assert bounds['originalProjection'], bounds
        assert bounds['overlaps'] == 0, bounds
        # Expanding/collapsing the key must never reproject the map.
        shapes = page.evaluate("nationalLayer.selectAll('path.state-path').nodes().map(node=>node.getAttribute('d'))")
        page.locator('#national-legend-toggle-btn').click()
        page.locator('#national-legend-toggle-btn').click()
        assert page.evaluate("nationalLayer.selectAll('path.state-path').nodes().map(node=>node.getAttribute('d'))") == shapes
        page.screenshot(path=str(OUT / f"national_house_{width}.png"))
    page.set_viewport_size(dict(width=1440, height=1000))
    page.evaluate("enterHouseView('48','Texas')")
    page.wait_for_function("houseView==='districts'", timeout=30000)
    assert not page.locator('#us-chamber-balance-dock').is_visible()
    # Returning to the same chamber used to hide the bar until results arrived.
    page.evaluate('''() => {
      window.originalFetch=window.fetch;
      window.fetch=(...args)=>originalFetch(...args).then(response=>String(args[0]).includes('/api/states/') || String(args[0]).includes('/api/us/chamber-call-counts/')
        ? new Promise(resolve=>setTimeout(()=>resolve(response),1600)) : response);
      zoomOutToNational();
    }''')
    page.wait_for_function("mode==='national' && !document.getElementById('us-chamber-balance-dock').classList.contains('hidden')", timeout=1000)
    assert page.locator('#us-house-balance-bar').is_visible()
    page.wait_for_timeout(1900)
    page.evaluate("window.fetch=window.originalFetch")
    page.mouse.move(1000, 900)
    page.locator('#map').click(position=dict(x=1200, y=800))
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / "national_house.png"))
    (OUT / "chamber_layout.json").write_text(json.dumps(dict(crossfade=fading, smallViewport=bounds), indent=2))
    # The ocean key also stays separate from the governor map's DC inset.
    page.evaluate("document.querySelector('#national-office-toggle [data-office=\"GOVERNOR\"]').click()")
    page.wait_for_function("nationalLayer.attr('data-office')==='GOVERNOR'", timeout=30000)
    assert not page.locator('#us-chamber-balance-dock').is_visible()
    page.wait_for_timeout(300)
    assert page.evaluate('''() => {
      const key=nationalLegendPanelEl.getBoundingClientRect();
      return nationalLayer.selectAll('path.state-path').nodes().every(node=>{const r=node.getBoundingClientRect();
        return !r.width || !r.height || key.left>=r.right || key.right<=r.left || key.top>=r.bottom || key.bottom<=r.top;});
    }''')
    page.emulate_media(reduced_motion='reduce')
    page.evaluate("document.querySelector('#national-office-toggle [data-office=\"SENATE\"]').click()")
    assert page.evaluate("getComputedStyle(usSenateBalanceBarEl).transitionDuration==='0s'")
    assert not page.errors


def test_house_deep_link_waits_for_races_and_correct_city_limits(browser_page):
    page = browser_page
    national(page, "HOUSE")
    race = page.evaluate("async () => (await fetch('/api/state/48/district/4809/races?office_type=HOUSE').then(r=>r.json())).find(r=>r.election_type==='GENERAL' && !r.is_runoff).id")
    page.evaluate('''race => {
      const original=window.fetch;
      window.fetch=(...args)=>original(...args).then(response=>String(args[0]).includes('/district/4809/races')
        ? new Promise(resolve=>setTimeout(()=>resolve(response),800)) : response);
      enterStateWithRaceSelected('48','Texas',race);
    }''', race)
    page.wait_for_function("race => selectedRaceId===race && raceSummaryEl.dataset.resultRace===String(race) && countyLayer.attr('data-result-race')===String(race)", arg=race, timeout=60000)
    page.wait_for_function("currentCityMarkers.length>=5", timeout=30000)
    assert page.evaluate("performance.getEntriesByType('resource').some(r=>r.name.includes('/district/4809/places?office_type=HOUSE&limit=5'))")
    texas = page.evaluate("currentCityMarkers.map(p=>p.name)")
    page.evaluate("enterHouseView('02','Alaska')")
    page.wait_for_function("houseViaAtLarge && currentStateFips==='02' && currentCityMarkers.length>=10", timeout=60000)
    assert page.evaluate("performance.getEntriesByType('resource').some(r=>r.name.includes('/api/state/02/places?limit=10'))")
    alaska = page.evaluate("currentCityMarkers.map(p=>p.name)")
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / "alaska_house_cities.png"))
    (OUT / "house_city_checks.json").write_text(json.dumps(dict(race=race, districtCities=texas, atLargeCities=alaska), indent=2))
    assert not page.errors
