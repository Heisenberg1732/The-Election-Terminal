"""Morocco's regional and local ballots are parallel nationwide maps."""
from pathlib import Path

from playwright.sync_api import expect
from tests.browser.test_metternich import browser  # noqa: F401
from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401


def open_morocco(browser, url):
    page=browser.new_page(viewport={'width':1440,'height':1000},reduced_motion='reduce')
    page.errors=[]
    page.on('pageerror',lambda error:page.errors.append(str(error)))
    page.goto(url,wait_until='domcontentloaded')
    page.wait_for_function('typeof enterMoroccoFromWorld==="function"')
    page.evaluate('enterMoroccoFromWorld()')
    return page


def test_either_ballot_opens_nationwide_and_clicks_are_leaf_cards(browser, readonly_server):
    page=open_morocco(browser,readonly_server)
    try:
        buttons=page.locator('#morocco-office-toggle button')
        expect(buttons).to_have_count(2)
        page.locator('[data-granularity="LOCAL"][data-office="HOUSE"]').click()
        page.wait_for_function('moroccoView==="constituencies" && moroccoLayer.selectAll("path.morocco-constituency-path").size()>50')
        actual=page.evaluate('''() => {
          const features=moroccoLayer.selectAll('path.morocco-constituency-path').data();
          const seats=features.flatMap(f=>moroccoPolygonConstituencies(f.properties));
          return {regions:new Set(features.map(f=>f.properties.regionId)).size,
            constituencies:new Set(features.flatMap(f=>f.properties.constituencies.map(c=>c.id))).size,seats:seats.reduce((s,c)=>s+c.seats,0),
            expected:moroccoConstituencyGeojson.features.length,painted:features.length};
        }''')
        assert actual['regions']==12 and actual['constituencies']==92 and actual['seats']==305,actual
        assert actual['expected']==actual['painted']
        expect(page.locator('#morocco-partylist-seats-panel')).not_to_be_visible()
        page.evaluate('''() => {
          svg.call(zoomBehavior.transform,d3.zoomIdentity.translate(20,10).scale(1.3));
          window.beforeMoroccoShapes=moroccoLayer.selectAll('path').nodes().map(p=>p.getAttribute('d'));
          selectMoroccoLocalConstituency(moroccoConstituencyGeojson.features[0]);
        }''')
        page.locator('#morocco-region-detail .left-results-card .candidate-row').first.wait_for(state='visible')
        assert page.evaluate('JSON.stringify(beforeMoroccoShapes)===JSON.stringify(moroccoLayer.selectAll("path").nodes().map(p=>p.getAttribute("d"))) && d3.zoomTransform(svg.node()).k===1.3')
        expect(page.locator('#morocco-candidate-list h3')).to_have_text('Nationwide Results')
        page.locator('[data-granularity="REGIONAL"][data-office="HOUSE"]').click()
        page.wait_for_function('moroccoView==="regions" && moroccoLayer.selectAll("path.morocco-region-path").size()===12')
        expect(page.locator('#morocco-region-detail .left-results-card')).to_have_count(0)
        assert page.evaluate('d3.zoomTransform(svg.node()).k')==1.3
        page.evaluate('enterMoroccoRegionDetail(moroccoGeojson.features[0].id)')
        page.locator('#morocco-region-detail .left-results-card .candidate-row').first.wait_for(state='visible')
        assert page.evaluate('moroccoView==="regions" && moroccoLayer.selectAll("path.morocco-constituency-path").size()===0')
        assert page.evaluate('Object.values(moroccoResults.regions).flatMap(r=>r.parties).reduce((s,p)=>s+(p.regionalSeats||0),0)')==90
        out=Path('output/audits/morocco_ballot_maps');out.mkdir(parents=True,exist_ok=True)
        page.screenshot(path=str(out/'regional.png'))
        page.locator('[data-granularity="LOCAL"][data-office="HOUSE"]').click()
        page.wait_for_function('moroccoLayer.selectAll("path.morocco-constituency-path").size()>50')
        page.evaluate('resetZoom()')
        page.screenshot(path=str(out/'local.png'))
        assert not page.errors
    finally:
        page.close()


def test_late_local_geometry_cannot_overwrite_a_new_tier_or_country(browser, readonly_server):
    page=open_morocco(browser,readonly_server)
    try:
        page.evaluate('''async()=>{
          await setMoroccoTier('REGIONAL');
          const native=window.fetch;window.restoreMoroccoFetch=()=>window.fetch=native;
          window.fetch=(...args)=>String(args[0]).includes('morocco_constituencies.geojson')
            ?native(...args).then(response=>new Promise(resolve=>window.releaseMoroccoLocal=()=>resolve(response)))
            :native(...args);
          window.oldMoroccoMap=setMoroccoTier('LOCAL');
        }''')
        page.wait_for_function('typeof releaseMoroccoLocal==="function"')
        page.evaluate('''async()=>{
          await setMoroccoTier('REGIONAL');releaseMoroccoLocal();await oldMoroccoMap;restoreMoroccoFetch();
        }''')
        assert page.evaluate('moroccoView==="regions" && moroccoLayer.selectAll("path.morocco-region-path").size()===12 && moroccoLayer.selectAll("path.morocco-constituency-path").size()===0')
        page.evaluate('''async()=>{
          const pending=setMoroccoTier('LOCAL');backToWorldMap();await pending;
        }''')
        assert page.evaluate('showingWorld && moroccoLayer.style("display")==="none"')
        page.evaluate('enterMoroccoFromWorld()')
        expect(page.locator('#morocco-office-toggle button.active')).to_have_count(0)
        assert page.evaluate('moroccoTier')=='REGIONAL'
        assert not page.errors
    finally:
        page.close()


def test_both_ballots_keep_shading_and_chamber_totals(browser, readonly_server):
    page=open_morocco(browser,readonly_server)
    try:
        for tier,selector in [('REGIONAL','path.morocco-region-path'),('LOCAL','path.morocco-constituency-path')]:
            page.evaluate('(tier)=>setMoroccoTier(tier)',tier)
            page.wait_for_function('(selector)=>moroccoLayer.selectAll(selector).size()>1',arg=selector)
            page.locator('#color-mode-toggle [data-mode="MARGIN"]').click()
            margin=page.evaluate('(selector)=>moroccoLayer.selectAll(selector).nodes().map(p=>p.getAttribute("fill"))',selector)
            page.locator('#color-mode-toggle [data-mode="RAW"]').click()
            page.wait_for_function('(data)=>JSON.stringify(moroccoLayer.selectAll(data.selector).nodes().map(p=>p.getAttribute("fill")))!==JSON.stringify(data.margin)',arg={'selector':selector,'margin':margin})
            assert page.evaluate('moroccoResults.parties.reduce((s,p)=>s+p.totalSeats,0)')==395
            expect(page.locator(f'#morocco-office-toggle [data-granularity="{tier}"]')).to_have_attribute('aria-pressed','true')
        assert not page.errors
    finally:
        page.close()
