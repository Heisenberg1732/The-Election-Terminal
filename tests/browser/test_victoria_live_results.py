"""Verify imported Victoria counts, portraits and shading in the existing UI."""
from pathlib import Path

from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401
from tests.browser.test_metternich import browser  # noqa: F401


def test_live_victoria_votes_portraits_and_shading(browser, readonly_server):
    context=browser.new_context(viewport={'width':1440,'height':1000})
    try:
        page=context.new_page(); errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.goto(readonly_server+'/',wait_until='domcontentloaded')
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100')
        page.evaluate('enterAustraliaFromWorld()')
        page.wait_for_function('australiaLayer.selectAll("path").size()>5')
        page.evaluate('enterAustraliaElection("VIC")')
        page.wait_for_function('australiaCode==="VIC" && australiaLayer.selectAll("path.australia-district-path").size()===88')
        summary=page.locator('#australia-candidate-list')
        page.wait_for_function('document.querySelectorAll("#australia-candidate-list .parl-votes").length>5')
        assert page.evaluate('Object.keys(australiaCurrent().results.districts).length')==88
        assert 'Jess Wilson (LIB)' in summary.inner_text()
        assert 'Ben Carroll (ALP)' in summary.inner_text()
        assert summary.locator('img[src*="/portraits/victoria/"]').count()==5
        assert page.evaluate('''() => Object.values(australiaCurrent().results.districts).every(d =>
          d.candidates.reduce((sum,c)=>sum+c.votes,0)===d.formal)''')
        page.evaluate('showAustraliaDistrictDetail("melbourne")')
        detail=page.locator('#australia-region-detail')
        page.wait_for_function('document.querySelectorAll("#australia-region-detail .candidate-row").length>1')
        assert 'Ellen Sandell' in detail.inner_text()
        assert detail.locator('img[src*="/portraits/victoria/"]').count()>0
        assert page.evaluate('''() => [...document.querySelectorAll('#australia-candidate-list,#australia-region-detail')]
          .every(el=>el.scrollWidth<=el.clientWidth+1)''')
        assert page.evaluate('''() => {
          const r=australiaCurrent().results;
          return r.parties.GRN.color==='#10A34A' && r.parties.ONP.color==='#F36F21'
            && australiaLayer.selectAll('path.australia-district-path').nodes().every(n=>
              n.getAttribute('fill')===ausDistrictColor(n.__data__.properties));
        }''')
        page.evaluate('zoomLayer.attr("transform","translate(10,10) scale(1.2)")')
        original=page.evaluate('zoomLayer.attr("transform")')
        page.evaluate('refreshAustraliaLive("VIC")')
        page.wait_for_function('!australiaResultsPending.VIC')
        assert page.evaluate('zoomLayer.attr("transform")')==original
        page.evaluate('resetZoom()')
        page.wait_for_timeout(400)
        out=Path('output/audits/victoria_live_2026-11-28');out.mkdir(parents=True,exist_ok=True)
        page.screenshot(path=str(out/'live_victoria.png'))
        page.evaluate('backToAustraliaStates()')
        page.wait_for_function('australiaView==="states"')
        assert page.evaluate('ausStateStatusColor("VIC")===MIXED_STATUS_WORLD_MAP_COLOR')
        assert not errors
    finally:
        context.close()
