"""Preferred-only hovers, split ballot cards, independent outcomes and green maps."""
import json
from pathlib import Path

from app.services.vic_projection import apply
from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401
from tests.browser.test_metternich import browser  # noqa: F401


def test_preference_display_and_independent_state_projection(browser,readonly_server):
    data=json.loads(Path('app/static/data/australia_vic_election_results.json').read_text(encoding='utf-8'))
    apply(data)
    context=browser.new_context(viewport={'width':1440,'height':1000})
    try:
        page=context.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        page.route('**/static/data/australia_vic_election_results.json*',lambda r:r.fulfill(json=data))
        page.goto(readonly_server+'/',wait_until='domcontentloaded')
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100',timeout=60000)
        page.evaluate('enterAustraliaFromWorld()')
        page.wait_for_function('australiaLayer.selectAll("path").size()>5')
        assert page.evaluate('ausStateStatusColor("VIC")===PERU_ACCENT_GREEN')
        assert page.evaluate('australiaWorldMapColor()===PERU_ACCENT_GREEN')
        page.evaluate('enterAustraliaElection("VIC")')
        page.wait_for_function('australiaCode==="VIC" && australiaCurrent().geojson')
        page.evaluate('''() => {
          const n=australiaLayer.selectAll('path.australia-district-path').nodes().find(n=>n.__data__.id==='euroa');
          n.dispatchEvent(new MouseEvent('mousemove',{bubbles:true,clientX:650,clientY:400}));
        }''')
        hover=page.locator('.map-tooltip').first
        assert hover.locator('.tooltip-candidate').count()==2
        text=hover.inner_text()
        assert 'Victoria' not in text and 'ABC' not in text and 'First preferences' not in text
        assert 'votes counted' not in text and 'votes left' in text and 'Expected Vote In' in text
        expected=data['districts']['euroa']['finalCount']['candidates']
        for c in expected:
            assert c['name'] in text and f"{c['votes']:,}" in text
        page.evaluate('showAustraliaDistrictDetail("euroa")')
        card=page.locator('#australia-region-detail')
        assert card.locator('[data-preference-stage]').evaluate_all('(els)=>els.map(e=>e.dataset.preferenceStage)')==['preferred','first']
        assert card.locator('[data-preference-stage="preferred"] .candidate-row').count()==2
        assert card.locator('[data-preference-stage="first"] .candidate-row').count()==len(data['districts']['euroa']['candidates'])
        assert page.evaluate('''() => {
          const d=australiaCurrent().results.districts.euroa, saved=d.finalCount;
          d.finalCount=null;
          const html=australiaDistrictTooltip({id:'euroa',name:'Euroa'});
          d.finalCount=saved;
          return html.includes('Preferred results unavailable') && !html.includes('tooltip-candidate');
        }''')
        summary=page.locator('#australia-candidate-list')
        page.wait_for_timeout(200)
        assert 'Projection pending' not in summary.inner_text() and 'ABC' not in summary.inner_text()
        if data['nationalProjection']['state']=='TOO_EARLY':
            assert summary.locator('.call-state-badge').inner_text().casefold()=='too early to call'
        # Rendering branches only; mathematical majority/minority logic is
        # tested independently. Synthetic states never enter production files.
        for kind in ['majority','minority']:
            page.evaluate('''kind => {
              australiaCurrent().results.nationalProjection={state:'PROJECTED',largestParty:'LIB',government:{bloc:'COALITION',type:kind}};
              renderAustraliaSidebar();
            }''',kind)
            page.wait_for_timeout(150)
            assert f'COALITION {kind.upper()}' in summary.inner_text()
            assert 'LARGEST PARTY' in summary.inner_text()
            assert 'Projection pending' not in summary.inner_text()
        page.evaluate('australiaCurrent().results.nationalProjection={state:"TOO_EARLY"};renderAustraliaSidebar()')
        page.wait_for_timeout(100)
        out=Path('output/audits/victoria_preferred_projection_2026-11-28');out.mkdir(parents=True,exist_ok=True)
        page.screenshot(path=str(out/'preferred_card.png'))
        assert page.evaluate('australiaCurrent().results.election.final') is False
        assert page.evaluate('australiaCurrent().results.voteEstimate.pctCounted')<100
        assert not errors
    finally: context.close()
