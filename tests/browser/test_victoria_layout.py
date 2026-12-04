# ruff: noqa: F811
"""Victoria uses the shared parliamentary summary through every count stage."""
import json
from pathlib import Path

from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401
from tests.browser.test_metternich import browser  # noqa: F401


def test_victoria_has_a_compact_summary_and_keeps_map_controls_and_live_results(browser, readonly_server):
    context = browser.new_context(viewport={"width": 1440, "height": 1000})
    try:
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        scheduled = json.loads((Path(__file__).resolve().parents[2]/'app/static/data/australia_vic_election_results.json').read_text(encoding='utf-8'))
        scheduled['districts']={}
        for key in ['firstPrefs','formal','seats','projectedSeats','council','voteEstimate','districtVoteEstimates','nationalProjection']: scheduled.pop(key,None)
        scheduled['election'].update(status='SCHEDULED',final=False,declaredSeats=0)
        page.route('**/static/data/australia_vic_election_results.json*', lambda route: route.fulfill(json=scheduled))
        page.goto(readonly_server + "/", wait_until="domcontentloaded")
        page.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100', timeout=60000)
        page.evaluate("enterAustraliaFromWorld()")
        page.wait_for_function('australiaLayer.selectAll("path").size()>5')
        page.evaluate("enterAustraliaElection('VIC')")
        page.wait_for_function('australiaCode==="VIC" && australiaLayer.selectAll("path.australia-district-path").size()===88')
        summary = page.locator("#australia-candidate-list")
        assert summary.locator("[data-australia-district]").count() == 0
        assert summary.locator(".candidate-list-scroll").count() == 1
        assert summary.locator(".candidate-row").count() > 3
        assert summary.locator(".parl-seats, .seat-change, .winner").count() == 0
        assert "Timeline" not in summary.inner_text()
        assert "nominations close" not in summary.inner_text().lower()
        assert "0% counted" in summary.inner_text()
        page.wait_for_function('!document.querySelector(".map-view-ghost,.map-navigation-mask")')
        page.evaluate('''() => {
          const path=australiaLayer.selectAll('path.australia-district-path').node();
          window.victoriaTestDistrict=path.__data__.id;
          path.dispatchEvent(new MouseEvent('click',{bubbles:true}));
        }''')
        detail = page.locator("#australia-region-detail")
        assert detail.locator("h4").inner_text()
        assert "No votes counted yet" in detail.inner_text()
        assert detail.locator(".candidate-row").count() == 0
        page.locator('#map-type-toggle button[data-map-type="POPULATION3D"]').click()
        page.wait_for_function('Object.keys(JSON.parse(document.getElementById("population3d")?.getAttribute("data-scene")||"{}").units||{}).length===88', timeout=60000)
        page.locator('#color-mode-toggle button[data-mode="RAW"]').click()
        assert page.evaluate('countyColorMode==="RAW"')
        page.locator('#map-type-toggle button[data-map-type="GEOGRAPHIC"]').click()
        page.wait_for_function('!document.getElementById("population3d") && getComputedStyle(australiaLayer.node()).display!=="none"')

        # Browser-only snapshots exercise later count stages with the existing
        # sourced baseline. Production data files are never written by this test.
        page.evaluate('''() => {
          const entry=australiaCurrent();window.victoriaTestOriginal=entry.results;
          const district=structuredClone(entry.results.previous.districts[victoriaTestDistrict]);
          district.candidates= district.candidates.map(c=>({...c,elected:c.name===district.winner.name}));
          district.finalCount={candidates:district.finalCount,total:district.formal};
          entry.results={...entry.results,election:{...entry.results.election,status:'COUNTING',final:false,declaredSeats:1},
            districts:{[victoriaTestDistrict]:district},seats:{[district.winner.partyId]:1},
            firstPrefs:entry.results.previous.firstPrefs};
          renderAustraliaSidebar();showAustraliaDistrictDetail(victoriaTestDistrict);
        }''')
        assert summary.locator(".parl-votes").count() > 0
        assert summary.locator(".seat-change, .winner").count() == 0
        assert "too early to call" in summary.inner_text().casefold()
        assert detail.locator(".candidate-row").count() > 0
        assert summary.locator("[data-australia-district]").count() == 0

        page.evaluate('''() => {
          const res=australiaCurrent().results;
          res.election={...res.election,status:'FINAL',final:true,declaredSeats:88};
          res.seats={...res.previous.seats};
          res.voteEstimate={available:true,estimated:false,pctCounted:100,remainingVotes:0,countedVotes:res.previous.formal};
          renderAustraliaSidebar();
        }''')
        assert "100% Expected Vote In" in summary.inner_text()
        assert summary.locator(".seat-change").count() > 0
        assert summary.locator(".candidate-row.winner").count() == 1
        page.evaluate('australiaCurrent().results=victoriaTestOriginal;backToAustraliaStates();enterAustraliaElection("SA")')
        page.wait_for_function('australiaCode==="SA"')
        assert summary.locator("[data-australia-district]").count() == 0
        assert summary.locator(".candidate-list-scroll").count() == 1
        assert summary.locator(".parl-seats").count() > 0
        assert not errors
    finally:
        context.close()
