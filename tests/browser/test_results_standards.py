"""Current results standards, declared candidates on future ballots and map navigation."""
from pathlib import Path
from playwright.sync_api import expect

from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401
from tests.browser.test_metternich import browser  # noqa: F401


def test_country_headings_portraits_and_seat_order(browser, readonly_server):
    page = browser.new_page(viewport={'width': 1440, 'height': 1000}, reduced_motion='reduce')
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        page.goto(readonly_server, wait_until='domcontentloaded')
        page.wait_for_function('typeof ResultPresentation !== "undefined"')
        page.evaluate('enterPeruFromWorld()')
        page.locator('#peru-office-toggle button').first.click()
        expect(page.locator('#peru-candidate-list > h3')).to_have_text('Nationwide Results')
        assert page.locator('#peru-candidate-list img.candidate-photo').first.evaluate('img=>{const s=getComputedStyle(img);return s.width===s.height && s.objectFit==="cover" && s.objectPosition==="50% 50%" && s.borderRadius==="50%"}')
        page.evaluate('''() => {
          const img=document.createElement('img');img.className='candidate-photo';img.id='portrait-format-probe';
          img.style.backgroundColor='#123456';img.src='/static/images/bulgaria_candidates/andrey_gurov.jpg';document.body.append(img);
        }''')
        expect(page.locator('#portrait-format-probe')).to_have_attribute('src', '/static/images/portraits/placeholder.svg')
        assert page.locator('#portrait-format-probe').evaluate('img=>img.style.backgroundColor') == 'rgb(18, 52, 86)'
        page.locator('#portrait-format-probe').evaluate('img=>img.remove()')
        page.evaluate('enterAustraliaFromWorld()')
        page.wait_for_function('australiaLayer.selectAll("path").size()>5')
        page.evaluate('enterAustraliaElection("VIC")')
        page.wait_for_function('australiaCode==="VIC" && document.querySelectorAll("#australia-candidate-list [data-result-seats]").length>2')
        expect(page.locator('#australia-candidate-list > h3')).to_have_text('Nationwide Results')
        page.wait_for_function('''() => { const n=[...document.querySelectorAll('#australia-candidate-list [data-result-seats]')].map(el=>+el.dataset.resultSeats);return n.every((v,i)=>!i||n[i-1]>=v); }''')
        assert page.locator('#australia-candidate-list .candidate-row').first.inner_text().find('(LIB)') >= 0
        # Corrections reorder by seats even when popular vote points elsewhere.
        page.evaluate('''() => {
          australiaCurrent().results.projectedSeats={ONP:22,LIB:15,ALP:1,GRN:1,NAT:4};
          renderAustraliaSidebar();
        }''')
        expect(page.locator('#australia-candidate-list .candidate-row').first).to_contain_text('(ONP)')
        assert not errors
    finally:
        page.close()


def test_future_lists_show_every_declared_candidate(browser, readonly_server):
    page = browser.new_page(viewport={'width':1440,'height':1000})
    try:
        page.goto(readonly_server+'/?year=2027', wait_until='domcontentloaded')
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100')
        page.evaluate('enterFranceFromWorld()')
        expect(page.locator('#france-candidate-list > h3')).to_have_text('Nationwide Results')
        page.wait_for_function('document.querySelectorAll("#france-candidate-list .candidate-row").length>5')
        page.evaluate('enterElsalvadorFromWorld()')
        expect(page.locator('#elsalvador-candidate-list > h3')).to_have_text('Nationwide Results')
        page.wait_for_function('document.querySelectorAll("#elsalvador-candidate-list .candidate-row").length>1')
        # An upcoming party list has no "Independent" row; any other file is shown as it is.
        assert page.evaluate("listedBallotData('italy_parties.json',{parties:[{name:'Independent'},{name:'A'}]}).parties.length") == 1
        assert page.evaluate("listedBallotData('held_results.json',{parties:[{name:'Independent'},{name:'A'}]}).parties.length") == 2
    finally:
        page.close()


def test_morocco_borders_vote_shading_seat_inset_and_algeria_unknown_votes(browser, readonly_server):
    page = browser.new_page(viewport={'width':1440,'height':1000}, reduced_motion='reduce')
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    try:
        page.goto(readonly_server, wait_until='domcontentloaded')
        page.wait_for_function('typeof enterMoroccoFromWorld === "function"')
        page.evaluate('enterMoroccoFromWorld()')
        page.locator('#morocco-office-toggle button').first.click()
        page.wait_for_function('moroccoResults && moroccoGeojson && moroccoLayer.selectAll("path.morocco-region-path").size()===12')
        expect(page.locator('#morocco-candidate-list > h3')).to_have_text('Nationwide Results')
        expect(page.locator('#morocco-partylist-seats-panel')).to_be_visible()
        assert page.locator('#morocco-partylist-seats-grid .national-seat-dot').count() == 90
        assert page.evaluate('moroccoGeojson.features.some(f=>moroccoRegionColor(f.id)!==NO_RESULT_COLOR)')
        out=Path('output/audits/presentation_2026-12-02');out.mkdir(parents=True,exist_ok=True)
        page.screenshot(path=str(out/'morocco_results.png'))
        assert page.evaluate('''() => {
          countyColorMode='MARGIN';
          const a=parliamentaryVoteColor([{color:'#ff0000',votes:60,seats:1},{color:'#0000ff',votes:40,seats:4}]);
          countyColorMode='RAW';
          const b=parliamentaryVoteColor([{color:'#ff0000',votes:60,seats:1},{color:'#0000ff',votes:40,seats:4}]);
          countyColorMode='MARGIN';return a!==b && b==='#ff0000';
        }''')
        page.evaluate('enterMoroccoRegionDetail(moroccoGeojson.features[0].id)')
        page.wait_for_function('moroccoLayer.selectAll("path.morocco-constituency-path").size()>0')
        page.wait_for_function('''() => {
          const names=new Set(moroccoLayer.selectAll('path.morocco-constituency-path').data().map(d=>d.properties.name));
          const dots=moroccoLayer.selectAll('.seat-dots-block').nodes();
          return dots.length>0 && dots.every(n=>names.has(n.dataset.name));
        }''')
        assert page.locator('#morocco-region-clip path').count() == 1
        assert page.evaluate('moroccoLayer.selectAll("path.morocco-constituency-path").nodes().every(n=>n.getAttribute("clip-path")==="url(#morocco-region-clip)")')
        assert page.evaluate('''() => {
          const props=moroccoLayer.select('path.morocco-constituency-path').datum().properties;
          const html=moroccoConstituencyTooltipHtml(props);
          const box=document.createElement('div');box.innerHTML=html;
          return box.querySelectorAll('img.candidate-photo').length>0 && !/Turnout|Capital:/.test(box.textContent);
        }''')
        page.screenshot(path=str(out/'morocco_region.png'))
        page.evaluate('backToMoroccoRegionMap()')
        page.wait_for_function('moroccoLayer.selectAll("path.morocco-region-path").size()===12')
        assert page.locator('path.morocco-constituency-path').count() == 0
        page.evaluate('enterAlgeriaFromWorld()')
        page.locator('#algeria-office-toggle button').first.click()
        page.wait_for_function('algeriaResults && algeriaLayer.selectAll("path.algeria-wilaya-path").size()>50')
        expect(page.locator('#algeria-candidate-list > h3')).to_have_text('Nationwide Results')
        assert page.evaluate('algeriaWilayaColor("DZ-01")===NO_RESULT_COLOR')
        page.evaluate('enterAlgeriaWilayaDetail("DZ-01")')
        expect(page.locator('#algeria-wilaya-detail')).to_contain_text('Adrar')
        assert not errors
        page.screenshot(path=str(out/'algeria_results.png'))
    finally:
        page.close()
