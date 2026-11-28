"""The national progress bar uses votes, not places or registered turnout."""
import json,math
from tests.browser.test_metternich import browser
from tests.test_nz_results import FIX,meta,live,NOW
from app.services import nz_results_client as source
from app.services.nz_results import merge


def test_vote_estimate_numbers_bar_and_new_batch_are_consistent(browser,server,meta):
    context=browser.new_context(viewport={'width':1440,'height':1000})
    try:
        page=context.new_page();errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        data=live(meta)
        data['statistics']=source.election_statistics((FIX/'statistics.xml').read_bytes(),NOW)
        data['national'].update(totalVotes=600000,reportingPct=8.5,reportedTurnoutPct=15.8)
        next(iter(data['national']['parties'].values()))['votes']=600000
        base=json.loads((FIX/'presentation.json').read_text())
        current=[merge(base,data,now=NOW)]
        page.route('**/api/nz/results',lambda route:route.fulfill(json=current[0]))
        page.route('**/api/nz/electorate/*/voting-places',lambda route:route.fulfill(json={'places':[],'mapped':0,'unmapped':0,'counted':0,'failed':[]}))
        page.goto(server+'/?country=NZL',wait_until='domcontentloaded')
        page.wait_for_function('nzResults?.voteEstimate?.available && activeCountryMap==="nz"')
        panel=page.locator('#nz-party-vote-summary')
        page.wait_for_function('document.querySelector("#nz-party-vote-summary").innerText.includes("2,335,163 Votes Estimated Remaining")')
        assert '20.4% Expected Vote In' in panel.inner_text()
        page.wait_for_function('''()=>{const fill=document.querySelector('#nz-party-vote-summary .reporting-bar-fill');
          return Math.abs(fill.getBoundingClientRect().width/fill.parentElement.getBoundingClientRect().width-.204)<.005;}''')
        assert '?' not in panel.inner_text() and '\ufffd' not in panel.inner_text()
        # Local panels keep their clearly-labelled actual place progress.
        page.evaluate('showNzElectorateDetail("Auckland Central")')
        assert 'voting places counted' in page.locator('#nz-electorate-detail').inner_text()
        assert '?' not in page.locator('#nz-electorate-detail').inner_text()
        data['national']['totalVotes']=700000
        next(iter(data['national']['parties'].values()))['votes']=700000
        data['revision']='estimate-next-batch'
        current[0]=merge(base,data,now=NOW)
        page.evaluate('refreshNzLive()')
        page.wait_for_function('document.querySelector("#nz-party-vote-summary .expected-votes-left").textContent.includes("2,235,163 Votes")')
        assert '2,235,163 Votes Estimated Remaining' in panel.inner_text()
        pct=math.floor(700000/2935163*10000)/100
        assert f'{math.floor(pct*10)/10:.1f}% Expected Vote In' in panel.inner_text()
        # Current published all-ballot estimate replaces historical valid-vote
        # turnout without turning 100% ordinary reporting into certification.
        data['national'].update(totalVotes=2418565,countedBallots=2432403,reportingPct=100)
        next(iter(data['national']['parties'].values()))['votes']=2418565
        data['revision']='official-current-ballot-estimate'
        current[0]=merge(base,data,now=NOW)
        page.evaluate('refreshNzLive()')
        page.wait_for_function('document.querySelector("#nz-party-vote-summary").innerText.includes("399,365 Votes Estimated Remaining")')
        assert '85.9% Expected Vote In' in panel.inner_text()
        page.wait_for_function('''()=>{const fill=document.querySelector('#nz-party-vote-summary .reporting-bar-fill');
          return Math.abs(fill.getBoundingClientRect().width/fill.parentElement.getBoundingClientRect().width-.859)<.005;}''')
        assert not current[0]['isFinal']
        assert not errors
        page.screenshot(path='output/audits/nz_estimate_2026-11-07/replay_browser.png')
    finally:
        context.close()
