"""Existing U.S. count block and gold remaining-vote scale work throughout VIC."""
import json
from pathlib import Path

from app.services.vic_vote_estimate import apply
from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401
from tests.browser.test_metternich import browser  # noqa: F401


def test_victoria_progress_shading_hover_tree_and_live_batch(browser,readonly_server):
    data=json.loads(Path('app/static/data/australia_vic_election_results.json').read_text(encoding='utf-8'))
    apply(data)
    context=browser.new_context(viewport={'width':1440,'height':1000})
    try:
        page=context.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        page.route('**/static/data/australia_vic_election_results.json*',lambda route:route.fulfill(json=data))
        page.goto(readonly_server+'/',wait_until='domcontentloaded')
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100', timeout=60000)
        page.evaluate('enterAustraliaFromWorld()')
        page.wait_for_function('australiaLayer.selectAll("path").size()>5')
        page.evaluate('enterAustraliaElection("VIC")')
        page.wait_for_function('australiaCode==="VIC" && australiaCurrent().results.voteEstimate?.available')
        summary=page.locator('#australia-candidate-list')
        progress=summary.locator('.aus-vote-progress')
        assert progress.locator('.reporting-bar').count()==1
        assert progress.locator('.reporting-bar-fill').evaluate('el=>parseFloat(el.style.width)')>0
        assert 'Expected Vote In' in progress.inner_text()
        assert 'Votes Estimated Remaining' in progress.inner_text()
        assert 'Votes Counted' not in progress.inner_text()
        assert progress.locator('.expected-votes-counted').count()==0
        page.wait_for_function('!document.querySelector(".map-view-ghost,.map-navigation-mask")')
        toggle=page.locator('#color-mode-toggle button[data-mode="VOTES_LEFT"]')
        assert toggle.is_visible()
        page.evaluate('zoomLayer.attr("transform","translate(10,10) scale(1.1)")')
        transform=page.evaluate('zoomLayer.attr("transform")')
        toggle.click()
        page.wait_for_function('countyColorMode==="VOTES_LEFT"')
        page.wait_for_timeout(350)
        assert page.evaluate('zoomLayer.attr("transform")')==transform
        assert page.evaluate('''() => australiaLayer.selectAll('path.australia-district-path').nodes().every(n=>
          n.getAttribute('fill')===votesLeftCountShade(ausVoteEstimate(australiaCurrent().results,n.__data__.id).remainingVotes,ausVotesLeftCap()))''')
        page.wait_for_function('document.body.innerText.includes("Estimated votes still to count in each district")')
        page.evaluate('''() => {
          const n=australiaLayer.selectAll('path.australia-district-path').nodes().find(n=>n.__data__.id==='albert-park');
          n.dispatchEvent(new MouseEvent('mousemove',{bubbles:true,clientX:650,clientY:400}));
        }''')
        tooltip=page.locator('.map-tooltip').first
        assert 'votes left' in tooltip.inner_text() and 'Expected Vote In' in tooltip.inner_text()
        page.evaluate('showAustraliaDistrictDetail("albert-park")')
        detail=page.locator('#australia-region-detail')
        assert detail.locator('.aus-vote-progress .reporting-bar').count()==1
        assert 'Votes Estimated Remaining' in detail.inner_text()
        assert page.evaluate('''() => [...document.querySelectorAll('#county-panel,#australia-region-detail,#color-mode-toggle')]
          .every(n=>n.scrollWidth<=n.clientWidth+1)''')
        out=Path('output/audits/victoria_votes_left_2026-11-28');out.mkdir(parents=True,exist_ok=True)
        page.screenshot(path=str(out/'votes_left_geographic.png'))
        page.locator('#map-type-toggle button[data-map-type="TREE"]').click()
        page.wait_for_function('mapType==="TREE" && populationTileLayer.selectAll("rect").size()>50')
        assert page.evaluate('ausTreeUnits(australiaCurrent()).every(u=>u.tooltipHtml.includes("votes left"))')
        page.screenshot(path=str(out/'votes_left_tree.png'))
        page.locator('#map-type-toggle button[data-map-type="GEOGRAPHIC"]').click()
        old=data['voteEstimate']['remainingVotes']
        data['districts']['albert-park']['formal']+=50
        data['districts']['albert-park']['candidates'][0]['votes']+=50
        apply(data)  # Synthetic batch stays in this intercepted test response.
        page.evaluate('refreshAustraliaLive("VIC")')
        page.wait_for_function('(old)=>australiaCurrent().results.voteEstimate.remainingVotes===old-50',arg=old)
        assert page.evaluate('countyColorMode')=='VOTES_LEFT'
        assert page.evaluate('australiaDistrictId')=='albert-park'
        page.evaluate('backToAustraliaStates();enterAustraliaElection("SA")')
        page.wait_for_function('australiaCode==="SA"')
        assert not toggle.is_visible()
        assert page.evaluate('countyColorMode')=='MARGIN'
        assert not errors
    finally:
        context.close()
