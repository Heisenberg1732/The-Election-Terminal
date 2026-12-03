"""One parliamentary summary, complete hovers and working shading controls."""
from pathlib import Path
from playwright.sync_api import expect

from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401
from tests.browser.test_metternich import browser  # noqa: F401


def test_sweden_one_combined_list_and_child_selection(browser, readonly_server):
    page = browser.new_page(viewport={"width": 1440, "height": 1000}, reduced_motion="reduce")
    try:
        page.goto(readonly_server, wait_until="domcontentloaded")
        page.wait_for_function('typeof enterSwedenFromWorld === "function"')
        page.evaluate('enterSwedenFromWorld()')
        page.locator('#sweden-office-toggle button').first.click()
        page.wait_for_function('swedenResults && swedenLayer.selectAll("path.sweden-valkrets-path").size()>1')
        expect(page.locator('#color-mode-toggle')).to_be_visible()
        expect(page.locator('#sweden-seats-panel .candidate-row')).to_have_count(0)
        page.evaluate('enterSwedenValkretsDetail(swedenGeojson.features[0].id)')
        page.wait_for_function('currentSwedenValkretsId && swedenPrecinctsLayer.selectAll("path").size()>0')
        expect(page.locator('#sweden-valkrets-detail .candidate-row')).to_have_count(0)
        expect(page.locator('#sweden-seats-panel .candidate-row')).to_have_count(0)
        expected = page.evaluate('swedenResults.valkretsar[currentSwedenValkretsId].parties.length')
        expect(page.locator('#sweden-candidate-list .candidate-row')).to_have_count(expected)
        out=Path('output/audits/international_portraits_2026-12-02');out.mkdir(parents=True,exist_ok=True)
        page.screenshot(path=str(out/'sweden_constituency.png'))
        page.evaluate('renderSwedenPrecinctCandidateList(swedenPrecinctsLayer.select("path").datum().id)')
        expect(page.locator('#sweden-seats-panel .candidate-row')).to_have_count(0)
    finally:
        page.close()


def test_russia_hover_votes_and_no_extra_candidate_link(browser, readonly_server):
    page = browser.new_page(viewport={"width": 1440, "height": 1000}, reduced_motion="reduce")
    try:
        page.goto(readonly_server, wait_until="domcontentloaded")
        page.wait_for_function('typeof enterRussiaFromWorld === "function"')
        page.evaluate('enterRussiaFromWorld()')
        page.locator('#russia-office-toggle button').first.click()
        page.wait_for_function('russiaResults && russiaLayer.selectAll("path").size()>1')
        expect(page.locator('#color-mode-toggle')).to_be_visible()
        expect(page.locator('#russia-disputed-link')).to_have_count(0)
        assert page.evaluate('''() => {
          const c=russiaAllConstituencies(russiaResults).find(c=>c.candidates.some(p=>p.votes>0));
          if (!c) throw Error('Fixture needs a district with reported votes');
          const box=document.createElement('div');box.innerHTML=russiaDistrictTooltipHtml(c);
          return box.querySelectorAll('.candidate-row').length===c.candidates.length
            && c.candidates.filter(p=>p.votes!=null).every(p=>box.textContent.includes(p.votes.toLocaleString()))
            && box.textContent.includes('WINNER');
        }''')
    finally:
        page.close()


def test_parliamentary_shading_switch_repaints_without_resetting_zoom(browser, readonly_server):
    page = browser.new_page(viewport={"width": 1440, "height": 1000}, reduced_motion="reduce")
    errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    try:
        page.goto(readonly_server, wait_until="domcontentloaded")
        page.wait_for_function('typeof enterDenmarkFromWorld === "function"')
        for country, enter, layer, selector in [
            ('denmark','enterDenmarkFromWorld','denmarkLayer','path.denmark-district-path'),
            ('morocco','enterMoroccoFromWorld','moroccoLayer','path.morocco-region-path'),
            ('sweden','enterSwedenFromWorld','swedenLayer','path.sweden-valkrets-path'),
        ]:
            page.evaluate(f'{enter}()')
            page.locator(f'#{country}-office-toggle button').first.click()
            page.wait_for_function(f'{layer}.selectAll("{selector}").size()>1')
            expect(page.locator('#color-mode-toggle')).to_be_visible()
            page.evaluate('svg.call(zoomBehavior.transform,d3.zoomIdentity.translate(10,20).scale(1.3))')
            page.locator('#color-mode-toggle [data-mode="MARGIN"]').click()
            page.wait_for_function('countyColorMode==="MARGIN"')
            margin=page.evaluate(f'{layer}.selectAll("{selector}").nodes().map(n=>n.getAttribute("fill"))')
            page.locator('#color-mode-toggle [data-mode="RAW"]').click()
            page.wait_for_function('countyColorMode==="RAW"')
            page.wait_for_function(f'JSON.stringify({layer}.selectAll("{selector}").nodes().map(n=>n.getAttribute("fill")))!==JSON.stringify({margin!r})')
            assert page.evaluate('d3.zoomTransform(svg.node()).k')==1.3
        assert not errors
    finally:
        page.close()


def test_spain_uses_reviewed_frontal_portraits(browser, readonly_server):
    page=browser.new_page(viewport={"width":1440,"height":1000},reduced_motion='reduce')
    try:
        page.goto(readonly_server,wait_until='domcontentloaded')
        page.wait_for_function('spainResults && spainCandidacies && spainOutgoing')
        page.evaluate('enterSpainFromWorld()')
        rows=page.locator('#spain-candidate-list .candidate-row')
        for name in ['Pedro Sánchez','Alberto Núñez Feijóo']:
            photo=rows.filter(has_text=name).first.locator('img.candidate-photo').first
            expected=page.evaluate('(name)=>window.PORTRAIT_DISPLAY.names[name]',name)
            assert '-studio-' in expected
            expect(photo).to_have_attribute('src',expected)
            assert photo.evaluate('async img=>{await img.decode();return img.naturalWidth===512 && img.naturalHeight===256}')
        expect(rows.filter(has_text='Santiago Abascal').first.locator('img.candidate-photo').first).to_have_attribute('src','/static/images/portraits/placeholder.svg')
        out=Path('output/audits/international_portraits_2026-12-02');out.mkdir(parents=True,exist_ok=True)
        page.screenshot(path=str(out/'spain_portraits.png'))
    finally:
        page.close()


def test_peru_and_colombia_requested_portraits_have_reviewed_headroom(browser, readonly_server):
    page=browser.new_page(viewport={'width':1440,'height':1000},reduced_motion='reduce')
    try:
        page.goto(readonly_server,wait_until='domcontentloaded')
        page.wait_for_function('typeof enterPeruFromWorld==="function"')
        page.evaluate('enterPeruFromWorld()')
        page.locator('#peru-office-toggle button').first.click()
        for key in ['Fujimori','Sanchez','Lopez Aliaga']:
            name=page.evaluate('(key)=>PERU_CANDIDATES[key].fullName',key)
            photo=page.locator('#peru-candidate-list .candidate-row').filter(has_text=name).first.locator('img.candidate-photo').first
            expected=page.evaluate('(name)=>window.PORTRAIT_DISPLAY.names[name]',name)
            assert '-studio-' in expected
            expect(photo).to_have_attribute('src',expected)
            assert photo.evaluate('async img=>{await img.decode();return img.naturalWidth===512 && img.naturalHeight===256}')
        page.screenshot(path='output/audits/broadcast_international_2026-12-02/peru_portraits.png')
        page.evaluate('enterColombiaFromWorld()')
        page.locator('#colombia-office-toggle button').first.click()
        photo=page.locator('#colombia-candidate-list .candidate-row').filter(has_text='Abelardo de la Espriella').first.locator('img.candidate-photo').first
        expected=page.evaluate('window.PORTRAIT_DISPLAY.names["Abelardo de la Espriella"]')
        expect(photo).to_have_attribute('src',expected)
        assert photo.evaluate('async img=>{await img.decode();return img.naturalWidth===512 && img.naturalHeight===256}')
        page.screenshot(path='output/audits/broadcast_international_2026-12-02/colombia_portrait.png')
    finally:
        page.close()
