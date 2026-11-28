"""NZ updates existing election rows without navigation or new UI styling."""
from copy import deepcopy
from datetime import datetime,timezone
import json
from pathlib import Path

from tests.browser.test_metternich import browser
from tests.test_nz_results import FIX,meta,live,NOW,national_xml,local_xml
from app.services import nz_results_client as source
from app.services.nz_results import merge


def test_live_votes_refresh_sidebar_map_hover_and_popup_without_reload(browser,server,meta):
    context=browser.new_context(viewport={'width':1440,'height':1000})
    try:
        page=context.new_page();errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        base=json.loads((FIX/'presentation.json').read_text())
        data=live(meta)
        preview=deepcopy(data)
        preview['national']=source.national(national_xml(),meta,NOW)
        preview['electorates']['1']=source.electorate(local_xml(meta),'1',meta,NOW)
        preview['revision']='empty'
        current=[merge(base,preview,now=NOW)]
        page.route('**/api/nz/results',lambda route:route.fulfill(json=current[0]))
        page.route('**/api/nz/electorate/*/voting-places',lambda route:route.fulfill(json={'places':[],'mapped':0,'unmapped':0,'counted':0,'failed':[]}))
        page.goto(server+'/?country=NZL',wait_until='domcontentloaded')
        page.wait_for_function('activeCountryMap==="nz" && nzLayer.selectAll("path.nz-electorate-path").size()===64')
        assert 'Awaiting first official results' in page.locator('#nz-party-vote-summary').inner_text()
        page.locator('#fullscreen-btn').click()
        page.evaluate('window.savedSvg=svg.node();window.savedCanvas=document.getElementById("pen-canvas");')
        current[0]=merge(base,data,now=NOW)
        page.wait_for_function('liveSocket && liveSocket.readyState===WebSocket.OPEN')
        page.evaluate('liveSocket.dispatchEvent(new MessageEvent("message",{data:JSON.stringify({type:"nz_results_update",revision:"live"})}))')
        page.wait_for_function('nzResults.totalVotes===100')
        assert '100.00%' in page.locator('#nz-party-vote-summary').inner_text()
        page.evaluate('showNzElectorateDetail("Auckland Central")')
        assert '100.00%' in page.locator('#nz-electorate-detail').inner_text()
        assert 'voting places counted' in page.locator('#nz-electorate-detail').inner_text()      # the green bar's line, at the bottom of the card
        assert 'too early to call' in page.locator('#nz-electorate-detail').inner_text().lower()       # the electorate's own status sits under the green bar
        assert page.evaluate('nzElectorateColor("Auckland Central")!==NZ_ELECTORATE_FLAT_COLOR')
        assert page.evaluate('nzElectorateTooltipHtml("Auckland Central").includes("100.00%")')
        page.wait_for_function('document.getElementById("country-key-body").textContent.includes("Greens")')
        page.locator('#nz-map-toggle button[data-granularity="MAORI"]').click()
        page.wait_for_function('nzLayer.selectAll("path.nz-electorate-path").size()===7')
        page.locator('#nz-map-toggle button[data-granularity="GENERAL"]').click()
        page.wait_for_function('nzLayer.selectAll("path.nz-electorate-path").size()===64')
        page.evaluate('showNzElectorateDetail("Auckland Central")')
        # A second accepted batch updates the already-open popup as well.
        data['national']=source.national(national_xml(150,'2026-11-07T19:31:00'),meta,NOW)
        data['electorates']['1']=source.electorate(local_xml(meta,votes=150,stamp='2026-11-07T19:31:00'),'1',meta,NOW)
        data['revision']='next'
        current[0]=merge(base,data,now=NOW)
        page.evaluate('refreshNzLive()')
        page.wait_for_function('nzResults.totalVotes===150')
        page.wait_for_function('document.getElementById("nz-electorate-detail").textContent.includes("150")')
        assert '150' in page.locator('#nz-electorate-detail').inner_text()
        assert page.evaluate('svg.node()===savedSvg && document.getElementById("pen-canvas")===savedCanvas && !!document.fullscreenElement')
        assert not errors
        out=Path('output/audits/nz_live_2026-11-07')
        page.screenshot(path=str(out/'replay_browser.png'))
    finally:
        context.close()


def test_failed_refresh_retains_last_votes_and_late_response_does_not_reopen_nz(browser,server,meta):
    context=browser.new_context()
    try:
        page=context.new_page();errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        data=merge(json.loads((FIX/'presentation.json').read_text()),live(meta),now=NOW)
        page.route('**/api/nz/results',lambda route:route.fulfill(json=data))
        page.goto(server+'/?country=NZL')
        page.wait_for_function('activeCountryMap==="nz" && nzResults?.totalVotes===100')
        page.unroute('**/api/nz/results')
        page.route('**/api/nz/results',lambda route:route.fulfill(status=503,body='unavailable'))
        page.evaluate('refreshNzLive()')
        assert page.evaluate('nzResults.totalVotes')==100
        page.evaluate('''async()=>{
          const original=window.fetch;let release;
          window.fetch=(...args)=>String(args[0]).includes('/api/nz/results')?new Promise(resolve=>release=()=>resolve(new Response(JSON.stringify(nzResults)))):original(...args);
          const pending=refreshNzLive();backToWorldMap();release();await pending;window.fetch=original;
        }''')
        assert page.evaluate('showingWorld && activeCountryMap!=="nz"')
        assert not errors
    finally:
        context.close()
