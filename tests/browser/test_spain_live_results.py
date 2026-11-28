"""Synthetic browser responses only; never publish simulated election votes."""
import copy
import json
from pathlib import Path

from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401
from tests.browser.test_metternich import browser  # noqa: F401


def test_spain_live_votes_shading_leaf_cards_refresh_and_senate(browser, readonly_server):
    root=Path(__file__).resolve().parents[2]
    payload=json.loads((root/'app/static/data/spain_election_results.json').read_text(encoding='utf-8'))
    madrid=next(k for k,v in payload['congress']['provinces'].items() if v['name']=='Madrid')
    rows=[{'id':'pp','abbrev':'PP','sourceName':'PP','votes':600,'votePct':60,'seats':2},
          {'id':'psoe','abbrev':'PSOE','sourceName':'PSOE','votes':400,'votePct':40,'seats':1}]
    payload['meta']['status']='COUNTING'
    payload['congress'].update(votes=1000,pctCounted=60,reportedSeats=3,parties=copy.deepcopy(rows))
    payload['congress']['provinces'][madrid].update(votes=1000,pctCounted=60,reportedSeats=3,parties=copy.deepcopy(rows))
    payload['senate'].update(votes=1000,pctCounted=60,reportedSeats=3,parties=copy.deepcopy(rows))
    candidates=[{**r,'name':n,'candidateId':n,'seats':1} for r,n in zip(rows,['Synthetic Senate A','Synthetic Senate B'])]
    payload['senate']['constituencies'][madrid].update(votes=1000,pctCounted=60,candidates=candidates)
    context=browser.new_context(viewport={'width':1440,'height':1000})
    try:
        page=context.new_page();errors=[]
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.route('**/static/data/spain_election_results.json*',lambda route:route.fulfill(json=payload))
        page.goto(readonly_server+'/',wait_until='domcontentloaded')
        page.wait_for_function('spainResults && spainCandidacies && spainOutgoing')
        page.evaluate('enterSpainFromWorld()')
        page.wait_for_function('activeCountryMap==="spain" && spainLayer.selectAll("path").size()>40')
        summary=page.locator('#spain-candidate-list')
        assert '600' in summary.inner_text() and '60.00%' in summary.inner_text()
        assert summary.locator('#spain-polling-block').count()==1
        assert summary.locator('.badge-winner').count()==0
        fill=page.evaluate('''() => spainLayer.selectAll('path').filter(d=>d.id==='''+json.dumps(madrid)+''').attr('fill')''')
        assert fill not in ['#d9d9d9','#D9D9D9','#9AA0A6',None]
        page.evaluate('''() => { const f=spainProvincesGeojson.features.find(f=>f.id==='''+json.dumps(madrid)+''');enterSpainConstituency(f); }''')
        detail=page.locator('#spain-province-detail')
        assert '600' in detail.inner_text() and 'madrid' in detail.inner_text().casefold()
        page.mouse.move(700,450);page.mouse.wheel(0,-200);page.wait_for_timeout(450)
        zoom=page.evaluate('d3.zoomTransform(svg.node()).toString()')
        payload['congress']['parties'][0].update(votes=700,votePct=70)
        payload['congress']['provinces'][madrid]['parties'][0].update(votes=700,votePct=70)
        page.evaluate('refreshSpainLive()')
        page.wait_for_function('document.getElementById("spain-province-detail").innerText.includes("700") && document.getElementById("spain-candidate-list").innerText.includes("700")')
        assert '700' in detail.inner_text() and '700' in summary.inner_text()
        assert page.evaluate('d3.zoomTransform(svg.node()).toString()')==zoom
        page.locator('#spain-office-toggle button[data-office="SENATE"]').click()
        page.wait_for_function('spainSenateGeojson && spainSenateGeojson.features.length===60')
        page.evaluate('''() => enterSpainConstituency(spainSenateGeojson.features.find(f=>f.id==='''+json.dumps(madrid)+'''))''')
        assert 'Synthetic Senate A' in detail.inner_text() and '600' in detail.inner_text()
        assert 'Synthetic Senate B' in detail.inner_text() and '400' in detail.inner_text()
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        assert not errors,errors
        audit=root/'output/audits/victoria_spain_readiness_2026-11-27'
        audit.mkdir(parents=True,exist_ok=True)
        page.screenshot(path=str(audit/'spain_synthetic_browser.png'))
    finally:
        context.close()
