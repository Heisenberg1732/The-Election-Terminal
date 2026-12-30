"""VIC uses ordinary winner badges, solid calls and shared progress formatting."""
import json
from pathlib import Path

from app.services.vic_projection import apply as apply_calls
from app.services.vic_vote_estimate import apply as apply_estimates
from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401
from tests.browser.test_metternich import browser  # noqa: F401


def test_candidate_calls_and_shared_count_progress_format(browser,readonly_server):
    data=json.loads(Path('app/static/data/australia_vic_election_results.json').read_text(encoding='utf-8'))
    apply_estimates(data)
    apply_calls(data)
    rid=next(rid for rid,d in data['districts'].items() if d.get('calledWinner'))
    winner=data['districts'][rid]['calledWinner']
    context=browser.new_context(viewport={'width':1440,'height':1000})
    try:
        page=context.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        page.route('**/static/data/australia_vic_election_results.json*',lambda r:r.fulfill(json=data))
        page.goto(readonly_server+'/',wait_until='domcontentloaded')
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100',timeout=60000)
        page.evaluate('enterAustraliaFromWorld()')
        page.wait_for_function('australiaLayer.selectAll("path").size()>5')
        page.evaluate('enterAustraliaElection("VIC")')
        page.wait_for_function('australiaCode==="VIC" && australiaCurrent().geojson')
        page.evaluate('(rid)=>showAustraliaDistrictDetail(rid)',rid)
        detail=page.locator('#australia-region-detail')
        page.wait_for_function('document.querySelector("#australia-region-detail .badge-winner")')
        assert 'WINNER' in detail.inner_text()
        for row in detail.locator('.candidate-row.winner').all(): assert winner['name'] in row.inner_text()
        assert page.evaluate('''({rid,party}) => {
          const res=australiaCurrent().results, path=australiaLayer.selectAll('path.australia-district-path').nodes().find(n=>n.__data__.id===rid);
          return path.getAttribute('fill')===ausShade(res.parties[party].color,ausTopShare(ausLive(res,rid)));
        }''',{'rid':rid,'party':winner['partyId']})
        assert not page.locator('.expected-votes-counted').count()
        assert 'Votes Counted' not in page.locator('#australia-candidate-list').inner_text()
        assert 'Votes Counted' not in detail.inner_text()
        assert page.evaluate('''() => {
          const summary=document.querySelector('#australia-candidate-list');
          const probe=document.createElement('div');probe.innerHTML=expectedVoteInHtml(.5,2000);summary.append(probe);
          const actual=summary.querySelector('.aus-vote-progress .expected-votes-left');
          const a=getComputedStyle(actual),b=getComputedStyle(probe.querySelector('.expected-votes-left'));
          const equal=['fontSize','fontStyle','color','marginTop','textAlign'].every(k=>a[k]===b[k]);probe.remove();return equal;
        }''')
        # Neither an independent projection nor an official seat declaration sets 100%.
        assert page.evaluate('(rid)=>ausVoteEstimate(australiaCurrent().results,rid).pctCounted',rid)<100
        page.evaluate('showAustraliaDistrictDetail("albert-park")')
        assert detail.locator('.badge-winner').count()==0
        assert detail.locator('.call-state-badge').count()==1
        assert page.evaluate('australiaCurrent().results.districts["albert-park"].called') is False
        page.locator('#color-mode-toggle button[data-mode="VOTES_LEFT"]').click()
        page.wait_for_timeout(350)
        assert page.evaluate('''rid => {
          const r=australiaCurrent().results,n=australiaLayer.selectAll('path.australia-district-path').nodes().find(n=>n.__data__.id===rid);
          return n.getAttribute('fill')===votesLeftCountShade(ausVoteEstimate(r,rid).remainingVotes,ausVotesLeftCap());
        }''',rid)
        page.locator('#color-mode-toggle button[data-mode="MARGIN"]').click()
        page.evaluate('(rid)=>showAustraliaDistrictDetail(rid)',rid)
        page.wait_for_timeout(350)
        out=Path('output/audits/victoria_calls_format_2026-11-28');out.mkdir(parents=True,exist_ok=True)
        page.screenshot(path=str(out/'called_constituency.png'))
        assert not errors
    finally: context.close()
