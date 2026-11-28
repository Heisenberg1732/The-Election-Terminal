"""The chamber bar ignores stale call-count responses."""
from pathlib import Path

import pytest

CHROME = r'C:/Program Files/Google/Chrome/Application/chrome.exe'
pytestmark = pytest.mark.skipif(not Path(CHROME).exists(), reason='needs Chrome')


def test_old_call_count_response_cannot_roll_the_bar_back(server):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=CHROME)
        page=browser.new_page()
        page.goto(server+'/',timeout=120000)
        page.wait_for_function('typeof renderChamberBalanceBar === "function"')
        page.evaluate("""() => {
          window.__counts = [];
          const original = window.fetch.bind(window);
          window.fetch = (url, init) => String(url).includes('/chamber-call-counts/')
            ? new Promise(resolve => __counts.push(resolve)) : original(url, init);
          mode = 'national'; showingWorld = false; currentNationalOfficeType = 'SENATE';
          const config = CHAMBER_BALANCE_CONFIGS.SENATE;
          config.cache = {totalSeats:100,seatsUp:35,majoritySeats:51,
            democratic:{notUp:34},republican:{notUp:31}};
          config.lastRevision = null;
          config.pendingCounts = null;
          renderChamberBalanceBar(config);
          // A new generation can start while a prior request is still resolving.
          // Normal same-generation renders share their unfinished request.
          config.pendingCounts = null;
          renderChamberBalanceBar(config);
          const result = d => ({ok:true,json:async()=>({calledDem:d,calledRep:0,calledOther:0,revision:String(d)})});
          __counts[1](result(3)); setTimeout(() => __counts[0](result(1)), 150);
        }""")
        page.wait_for_timeout(900)
        assert page.evaluate('CHAMBER_BALANCE_CONFIGS.SENATE.lastCounts.calledDem')==3
        assert page.locator('#senate-balance-total-dem .senate-balance-count').inner_text()=='37'
        browser.close()
