"""Real paired UI, actual map hover handlers, pen-only hover and fast transport."""
import json
from pathlib import Path

from tests.browser.test_metternich import browser  # noqa: F401
from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401
from tests.browser.test_remote_pointer_scroll import pair  # noqa: F401


def test_country_and_county_hover_follow_pen_and_preserve_fullscreen(pair):
    display, control = pair
    control.evaluate('''() => {
      window.sentHover=[];const original=WebSocket.prototype.send;
      WebSocket.prototype.send=function(data){
        try{const m=JSON.parse(data);if(m.type==='hover-sync')sentHover.push(m);}catch{}
        return original.call(this,data);
      };
    }''')
    # This test measures hover delivery on an existing map, not the separate
    # world status/geometry download performed on first opening that view.
    control.evaluate('async() => {await worldMapData();backToWorldMap();}')
    control.wait_for_function('showingWorld && worldLayer.selectAll("path").size()>100')
    control.wait_for_function('!document.querySelector(".map-view-ghost,.map-navigation-mask")')
    display.wait_for_function('document.querySelectorAll(".country-path").length>100 && [...document.querySelectorAll(".world-layer")].some(e=>getComputedStyle(e).display!=="none")')
    # Send only PointerEvents, as some S Pen browsers do; the existing D3
    # tooltip handler must still run, without changing ink or selecting a race.
    control.evaluate('''() => {
      window.originalInk=penStrokes.length;
      const el=worldLayer.selectAll('path').filter(d=>d.id==='DNK').node(), r=el.getBoundingClientRect();
      el.dispatchEvent(new PointerEvent('pointermove',{bubbles:true,pointerType:'pen',buttons:0,
        clientX:r.left+r.width/2,clientY:r.top+r.height/2}));
    }''')
    try:
        display.locator('#remote-hover-tooltip').wait_for(state='visible', timeout=5000)
    except Exception as error:
        report = {'sent': control.evaluate('sentHover.slice(-4)'),
                  'source': control.locator('body > .map-tooltip:not(#remote-hover-tooltip)').first.evaluate('(e)=>({html:e.innerHTML,style:e.style.cssText})'),
                  'display': display.evaluate('({path:location.pathname+location.search,html:document.getElementById("remote-hover-tooltip").outerHTML})'),
                  'bounds': control.evaluate("worldLayer.selectAll('path').filter(d=>d.id==='DNK').node().getBoundingClientRect().toJSON()")}
        raise AssertionError(report) from error
    assert 'Denmark' in display.locator('#remote-hover-tooltip').inner_text()
    local = control.locator('body > .map-tooltip:not(#remote-hover-tooltip)').first
    assert local.inner_text() == display.locator('#remote-hover-tooltip').inner_text()
    assert control.evaluate('penStrokes.length===originalInk')
    control.evaluate('''() => {
      worldLayer.selectAll('path').filter(d=>d.id==='DNK').node().dispatchEvent(new MouseEvent('mouseleave'));
    }''')
    display.locator('#remote-hover-tooltip').wait_for(state='hidden')
    control.evaluate("enterUnitedStatesFromWorld();enterStateView('26','Michigan','SENATE')")
    control.wait_for_function('currentStateFips==="26" && countyLayer.selectAll("path.county-path").size()>80')
    display.wait_for_function('document.querySelectorAll(".county-path").length>80')
    control.wait_for_function('!document.querySelector(".map-view-ghost,.map-navigation-mask")')
    control.locator('#race-list li[data-race-id]').first.click()
    control.wait_for_function("countyLayer.selectAll('path.county-path').data().some(d=>d.properties.name.includes('Wayne') && d.properties.has_results)")
    control.wait_for_timeout(750)
    control.evaluate('''() => {
      const el=countyLayer.selectAll('path.county-path').filter(d=>d.properties.name.includes('Wayne')).node();
      const r=el.getBoundingClientRect();
      el.dispatchEvent(new MouseEvent('mousemove',{bubbles:true,clientX:r.left+r.width/2,clientY:r.top+r.height/2}));
    }''')
    display.locator('#remote-hover-tooltip').wait_for(state='visible')
    assert 'Wayne' in display.locator('#remote-hover-tooltip').inner_text()
    assert display.locator('#remote-hover-tooltip .tooltip-candidate').count() > 0
    assert local.inner_text() == display.locator('#remote-hover-tooltip').inner_text()
    assert display.evaluate('document.fullscreenElement!==null')
    assert display.evaluate('''() => {
      const r=document.getElementById('remote-hover-tooltip').getBoundingClientRect();
      return r.left>=0 && r.top>=0 && r.right<=innerWidth && r.bottom<=innerHeight;
    }''')
    # Stationary hover is kept alive; reconnecting a display must request it.
    display.wait_for_timeout(1800)
    assert display.locator('#remote-hover-tooltip').is_visible()
    display.reload(wait_until='domcontentloaded')
    display.locator('#remote-hover-tooltip').wait_for(state='visible', timeout=60000)
    assert 'Wayne' in display.locator('#remote-hover-tooltip').inner_text()
    control.evaluate('window.dispatchEvent(new Event("blur"))')
    display.locator('#remote-hover-tooltip').wait_for(state='hidden')


def test_hover_latency_sanitization_and_no_map_replacement(pair):
    display, control = pair
    control.wait_for_timeout(1200)
    control.evaluate('''() => {
      window.hoverChannels=[];const original=WebSocket.prototype.send;
      WebSocket.prototype.send=function(data){
        try{if(JSON.parse(data).type==='hover-sync')hoverChannels.push(this.url);}catch{}
        return original.call(this,data);
      };
    }''')
    display.evaluate(r'''() => {
      window.hoverMeasurements=[];window.originalSvg=document.querySelector('#map svg');
      new MutationObserver(()=>{
        const e=document.getElementById('remote-hover-tooltip');
        const m=e.textContent.match(/hover-probe-(\d+)/);
        if(m && getComputedStyle(e).display!=='none')hoverMeasurements.push({i:+m[1],at:Date.now()});
      }).observe(document.getElementById('remote-hover-tooltip'),{subtree:true,childList:true,attributes:true});
    }''')
    sent = control.evaluate('''async() => {
      const times=[],tip=document.querySelector('body > .map-tooltip:not(#remote-hover-tooltip)');
      for(let i=0;i<20;i++){
        times.push(Date.now());tip.innerHTML=`<strong>hover-probe-${i}</strong>`;
        tip.style.display='block';await new Promise(r=>setTimeout(r,75));
      }return times;
    }''')
    display.wait_for_function('hoverMeasurements.some(r=>r.i===19)')
    received = display.evaluate('hoverMeasurements')
    timings = [next(r['at'] for r in received if r['i'] == i) - at for i, at in enumerate(sent)]
    assert max(timings) <= 1000, timings
    # A live/background map refresh is legitimate during these 20 samples.
    # SVG identity is checked below around the isolated widget mutation, and
    # independently by the streamed-map regression.
    report = {'hover_end_to_end_ms': timings, 'maximum_ms': max(timings),
              'median_ms': sorted(timings)[len(timings)//2],
              'environment': 'Same laptop, two Chrome contexts, different viewport sizes; not physical tablet'}
    out = Path('output/audits/broadcast_hover_2026-11-12')
    out.mkdir(parents=True, exist_ok=True)
    (out/'hover-latency.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    control.evaluate('''() => {
      document.querySelector('body > .map-tooltip:not(#remote-hover-tooltip)').innerHTML=
        '<strong>Safe tooltip</strong><img src="/nonexistent-test-image" onerror="window.hoverInjected=true">'+
        '<script>window.hoverInjected=true</script><style>body{--hover-injection:1}</style><input autofocus>';
    }''')
    display.wait_for_function('document.getElementById("remote-hover-tooltip").textContent.includes("Safe tooltip")')
    assert display.evaluate('''() => !window.hoverInjected &&
      !document.querySelector('#remote-hover-tooltip script,#remote-hover-tooltip style,#remote-hover-tooltip input,#remote-hover-tooltip [onerror]')''')
    assert display.evaluate('getComputedStyle(document.body).getPropertyValue("--hover-injection").trim()===""')
    # Pointer hover traffic uses its dedicated lane, not the map's connection.
    assert control.evaluate('hoverChannels.length>0 && hoverChannels.every(url=>url.includes("channel=input"))')
    control.wait_for_timeout(300)
    display.evaluate('window.widgetSvg=document.querySelector("#map svg")')
    widget_style = control.evaluate('''() => {
      const e=document.getElementById('map-widget-layer'),before=e.style.cssText;
      e.style.transform='translate(12px,24px) scale(.8)';return before;
    }''')
    display.wait_for_function('''() => {
      const m=new DOMMatrixReadOnly(document.getElementById('map-widget-layer').style.transform);
      return Math.abs(m.e-12)<.01 && Math.abs(m.f-24)<.01 && Math.abs(m.a-.8)<.01;
    }''')
    assert display.evaluate('widgetSvg===document.querySelector("#map svg")'), widget_style
    control.evaluate('''() => {
      document.getElementById('zoom-control').classList.add('hidden');
      document.getElementById('back-to-world-btn').style.display='none';
      document.querySelector('#map svg.app-svg').setAttribute('viewBox','0 0 1024 768');
    }''')
    display.wait_for_function('document.querySelector("#map svg.app-svg").getAttribute("viewBox")==="0 0 1024 768" && document.getElementById("zoom-control").classList.contains("hidden")')
    assert display.evaluate('widgetSvg===document.querySelector("#map svg")')


def test_hidden_geometry_is_omitted_and_restored_when_shown(pair):
    display, control = pair
    control.evaluate('''() => {
      const ns='http://www.w3.org/2000/svg',g=document.createElementNS(ns,'g');
      g.id='hidden-geometry-probe';g.style.display='none';
      const path=document.createElementNS(ns,'path');path.id='hidden-path-probe';
      path.setAttribute('d','M0 0L10 0L10 10Z');g.appendChild(path);document.querySelector('#map svg').appendChild(g);
    }''')
    display.locator('#hidden-geometry-probe').wait_for(state='attached')
    assert display.locator('#hidden-path-probe').count() == 0
    control.evaluate('document.getElementById("hidden-geometry-probe").style.display=""')
    display.locator('#hidden-path-probe').wait_for(state='attached')
    control.evaluate('document.getElementById("hidden-path-probe").setAttribute("fill","#123456")')
    display.wait_for_function('document.getElementById("hidden-path-probe").getAttribute("fill")==="#123456"')
    control.evaluate('document.getElementById("hidden-geometry-probe").setAttribute("display","none")')
    display.wait_for_function('document.getElementById("hidden-geometry-probe").getAttribute("display")==="none" && !document.getElementById("hidden-path-probe")')
    control.evaluate('document.getElementById("hidden-geometry-probe").removeAttribute("display")')
    display.locator('#hidden-path-probe').wait_for(state='attached')
    assert display.evaluate('!!document.fullscreenElement')
