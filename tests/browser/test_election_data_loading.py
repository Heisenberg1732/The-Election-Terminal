# ruff: noqa: F811
"""Real result loading, parallel requests, and stale race/subdivision safety."""
from tests.browser.test_map_control_transitions import browser_page, readonly_server  # noqa: F401
import pytest


def enter_state(page, url, fips, name):
    page.goto(url + '/?office=SENATE', wait_until='domcontentloaded')
    page.wait_for_function('typeof enterStateView==="function" && nationalLayer.selectAll("path").size()>40')
    page.evaluate('''args=>{enterStateView(args[0],args[1],'SENATE');}''', [fips,name])
    page.wait_for_function('document.querySelector("#race-list li[data-race-id]") && countyLayer.selectAll("path").size()>20')


def test_summary_and_map_fetch_together_and_primary_colours_wait_for_summary(browser_page, readonly_server):
    page = browser_page
    enter_state(page, readonly_server, '48', 'Texas')
    page.evaluate('''async () => {
      await Promise.all([...raceResultsFetches.values(), ...countyGeometryRequests.values()]);
      const li=document.querySelector('#race-list li[data-race-id]');
      window.testRace=Number(li.dataset.raceId);
      delete raceResultsCache[racePayloadKey('48',testRace)];
      const original=window.fetch;
      window.dataCalls=[];
      window.fetch=(...args)=>{
        const url=String(args[0]);dataCalls.push(url);
        const request=original(...args);
        return url.includes('/race/'+testRace+'/results')
          ? request.then(response=>new Promise(resolve=>{window.releaseSummary=()=>resolve(response);})) : request;
      };
      li.click();
    }''')
    page.wait_for_function('typeof releaseSummary==="function" && dataCalls.some(u=>u.includes("race_id="+testRace) && u.includes("include_geometry=false"))')
    assert page.evaluate('raceSummaryEl.textContent.includes("Loading results")')
    page.evaluate('releaseSummary()')
    page.wait_for_function('raceSummaryEl.dataset.resultRace===String(testRace) && raceSummaryEl.querySelector(".candidate-row") && countyLayer.attr("data-result-race")===String(testRace)')
    assert page.evaluate('lastCountyFeatures.some(f=>f.properties.has_results)')
    assert not page.errors


def test_old_states_race_row_cannot_select_a_race_in_the_new_state(browser_page, readonly_server):
    page = browser_page
    enter_state(page, readonly_server, '48', 'Texas')
    page.evaluate('''() => {
      window.oldRaceRow=document.querySelector('#race-list li[data-race-id]');
      window.oldRaceId=Number(oldRaceRow.dataset.raceId);
      enterStateView('26','Michigan','SENATE');
      oldRaceRow.click();
    }''')
    assert page.evaluate('currentStateFips==="26" && selectedRaceId!==oldRaceId')
    assert not page.errors


def test_late_polling_and_finance_replies_cannot_overwrite_the_next_race(browser_page, readonly_server):
    page = browser_page
    enter_state(page, readonly_server, '48', 'Texas')
    page.evaluate('''() => {
      cancelMapOverlayRequests();
      window.originalFetch=window.fetch;
      window.optionalReleases=[];
      window.fetch=(url,options)=>String(url).endsWith('/polling') || String(url).endsWith('/fundraising')
        ? new Promise(resolve=>optionalReleases.push(()=>resolve({ok:true,json:()=>Promise.resolve({available:true})})))
        : originalFetch(url,options);
      window.optionalPaints=[];
      window.renderPollingSummary=()=>optionalPaints.push('polling');
      window.renderFundraisingSummary=()=>optionalPaints.push('fundraising');
      const race=Number(document.querySelector('#race-list li[data-race-id]').dataset.raceId);
      selectedRaceId=race;
      window.optionalDone=Promise.all([fetchPolling('48',race),fetchFundraising('48',race,{election_type:'GENERAL',office_type:'SENATE'})]);
      selectedRaceId=race+1;
      optionalReleases.forEach(release=>release());
    }''')
    page.evaluate('optionalDone')
    assert page.evaluate('optionalReleases.length===2 && optionalPaints.length===0')
    assert not page.errors


def test_subdivision_transition_ignores_a_late_municipality_response(browser_page, readonly_server):
    page = browser_page
    enter_state(page, readonly_server, '26', 'Michigan')
    page.evaluate('document.querySelector("#race-list li[data-race-id]").click()')
    page.wait_for_function('raceSummaryEl.querySelector(".candidate-row") && countyLayer.attr("data-result-race")===String(selectedRaceId)')
    page.evaluate('''async () => {
      await Promise.all(Object.values(municipalElectionPrefetch));
      const original=window.fetch;
      window.fetch=(...args)=>{
        const url=String(args[0]);const request=original(...args);
        return url.includes('/municipalities.geojson') && url.includes('race_id='+selectedRaceId)
          ? request.then(response=>new Promise(resolve=>{window.releaseMunicipal=()=>resolve(response);})) : request;
      };
      window.motionCalls=[];
      document.querySelector('#subdivision-toggle [data-subdivision=MUNICIPALITY]').click();
    }''')
    page.wait_for_function('typeof releaseMunicipal==="function"')
    page.locator('#subdivision-toggle [data-subdivision=COUNTY]').click()
    page.wait_for_function('countyLayer.attr("data-subdivision")==="county" && !document.querySelector(".map-navigation-ghost")')
    page.evaluate('releaseMunicipal()')
    page.wait_for_timeout(300)
    assert page.evaluate('subdivisionMode==="COUNTY" && countyLayer.attr("data-subdivision")==="county" && lastCountyFeatures.length===83')
    assert page.evaluate('motionCalls.some(c=>c.el.dataset.navigation==="changeSubdivisions")')
    assert not page.errors


@pytest.mark.parametrize('district', [False, True])
def test_subdivision_switch_keeps_camera_geographic_frame_and_controls_inside_panel(browser_page, readonly_server, district):
    page = browser_page
    if district:
        enter_state(page, readonly_server, '42', 'Pennsylvania')
        page.evaluate('''() => { currentNationalOfficeType='HOUSE'; enterHouseView('42','Pennsylvania','4201'); }''')
        page.wait_for_function('currentDistrictFips==="4201" && countyLayer.selectAll("path").size()>0')
    else:
        enter_state(page, readonly_server, '26', 'Michigan')
    page.wait_for_function('getComputedStyle(document.querySelector("#subdivision-toggle")).display==="flex" && !document.querySelector(".map-navigation-ghost")')
    page.wait_for_function('''() => {
      const context=currentDistrictFips ? `district:${currentStateFips}:${currentNationalOfficeType}:${currentDistrictFips}` : `state:${currentStateFips}`;
      const {width,height}=dims();const pad=Math.min(width,height)*MAP_PADDING_RATIO;
      return subdivisionProjections.has(`${context}:${width}:${height}:${pad}`);
    }''')
    page.evaluate('''() => {
      const context=currentDistrictFips ? `district:${currentStateFips}:${currentNationalOfficeType}:${currentDistrictFips}` : `state:${currentStateFips}`;
      const {width,height}=dims();
      const pad=Math.min(width,height)*MAP_PADDING_RATIO;
      window.originalProjection=subdivisionProjections.get(`${context}:${width}:${height}:${pad}`);
      const point=originalProjection(currentDistrictFips ? [-75,40.1] : [-83.1,42.3]);
      const transform=d3.zoomIdentity.translate(width/2-point[0]*3,height/2-point[1]*3).scale(3);
      svg.call(zoomBehavior.transform,transform);
      window.originalCamera=String(d3.zoomTransform(svg.node()));
      window.motionCalls=[];
    }''')
    for subdivision in ('MUNICIPALITY', 'COUNTY'):
        page.locator(f'#subdivision-toggle [data-subdivision={subdivision}]').click()
        page.wait_for_function('''subdivision => countyLayer.attr('data-subdivision')===subdivision
          && !document.querySelector('.map-navigation-ghost')''', arg='municipal' if subdivision == 'MUNICIPALITY' else 'county')
        assert page.evaluate('String(d3.zoomTransform(svg.node()))===originalCamera')
        assert page.evaluate('''() => {
          const path=countyLayer.select('path');
          return path.attr('d')===d3.geoPath(originalProjection)(path.datum());
        }''')
    assert page.evaluate('''motionCalls.filter(c=>c.el.dataset.navigation==='changeSubdivisions')
      .every(c=>c.frames.every(frame=>!frame.transform || frame.transform==='scale(1)' || frame.transform==='translate(0px,0px) scale(1)'))''')
    for width in (1440, 1024):
        page.set_viewport_size({'width':width,'height':1000})
        page.wait_for_timeout(250)
        assert page.evaluate('''() => {
          const control=document.querySelector('#subdivision-toggle');
          const panel=document.querySelector('#county-panel');
          return control.scrollWidth<=control.clientWidth+1 &&
            [...control.children].every(el=>el.getBoundingClientRect().right<=panel.getBoundingClientRect().right-4);
        }''')
    assert not page.errors
