# ruff: noqa: F811
"""Actual browser paints under bulk-map traffic and a stalled application loop."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

import pytest

from tests.browser.test_metternich import browser  # noqa: F401
from tests.browser.test_remote_pointer_scroll import pair  # noqa: F401
from tests.test_broadcast_relay_process import free_port

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT/'output/audits/broadcast_consistency_2026-11-12'


@pytest.fixture(scope='module')
def test_server_info():
    existing = os.environ.get('ELECTION_TEST_SERVER_URL')
    if existing:
        yield {'url': existing.rstrip('/'), 'can_block': False}
        return
    port, relay_port = free_port(), free_port()
    script = f'''
import asyncio,time
from contextlib import asynccontextmanager
from app.main import app
from app.services.broadcast_relay import relay
import uvicorn
relay.port={relay_port}
relay.origin_port={port}
@asynccontextmanager
async def readonly(app):
    await relay.start()
    try: yield
    finally: await relay.stop()
app.router.lifespan_context=readonly
@app.get('/audit/block-parent')
async def block():
    time.sleep(2)
    return {{'blocked_ms':2000}}
@app.get('/audit/restart-relay')
async def restart():
    await relay.stop()
    await asyncio.sleep(2)
    await relay.start()
    return {{'ready':bool(relay.public_port)}}
@app.get('/audit/relay-info')
def info():
    return {{'pid':relay.process.pid}}
uvicorn.run(app,host='127.0.0.1',port={port},log_level='warning')
'''
    env = {**os.environ, 'REMOTE_RELAY_ENABLED': '1',
           'PYTHONPATH': os.pathsep.join([str(ROOT)]+[str(p) for p in sys.path if p])}
    executable = getattr(sys, '_base_executable', sys.executable) if os.name == 'nt' else sys.executable
    process = subprocess.Popen([executable, '-u', '-B', '-c', script], cwd=ROOT, env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    url = f'http://127.0.0.1:{port}'
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(url+'/api/remote/rooms', timeout=.5).close()
                break
            except OSError:
                assert process.poll() is None, 'read-only test server exited'
                time.sleep(.1)
        else:
            pytest.fail('read-only broadcast server did not start')
        yield {'url': url, 'can_block': True}
    finally:
        from app.remote_relay import parent_handle
        with urllib.request.urlopen(url+'/audit/relay-info', timeout=4) as response:
            child_pid=json.load(response)['pid']
        if os.name=='nt':
            alive,close=parent_handle(child_pid)
        else:
            def alive():
                try:
                    os.kill(child_pid,0)
                    return True
                except ProcessLookupError:
                    return False
            close=lambda:None
        process.terminate()
        process.wait(timeout=5)
        # Closing the listening port alone isn't enough: no native worker
        # may remain stuck in graceful shutdown after its parent exits.
        try:
            for _ in range(80):
                if not alive():break
                time.sleep(.1)
            else:pytest.fail('broadcast worker outlived its test parent')
        finally:close()


@pytest.fixture(scope='module')
def readonly_server(test_server_info):
    return test_server_info['url']


@pytest.mark.parametrize('repeat', range(3))
def test_hover_paints_within_one_second_during_bulk_updates_and_parent_stalls(pair, test_server_info, repeat):
    display, control = pair
    assert control.evaluate('Number.isInteger(window.REMOTE_RELAY_PORT)')
    display.wait_for_function('document.querySelectorAll(".state-path[data-remote-node]").length>40')
    control.wait_for_timeout(500)
    display.evaluate(r'''() => {
      window.auditPaints=[];
      new MutationObserver(()=>{
        const tip=document.getElementById('remote-hover-tooltip'),m=tip.textContent.match(/consistency-(\d+)/);
        if(!m || getComputedStyle(tip).display==='none')return;
        const i=+m[1];if(auditPaints.some(r=>r.i===i))return;
        const row={i,dom:Date.now(),paint:null};auditPaints.push(row);
        requestAnimationFrame(()=>requestAnimationFrame(()=>{row.paint=Date.now();}));
      }).observe(document.getElementById('remote-hover-tooltip'),{subtree:true,childList:true,attributes:true});
    }''')
    control.evaluate('''() => {
      window.auditSent=[];const native=WebSocket.prototype.send;
      WebSocket.prototype.send=function(data){
        const m=JSON.parse(data);if(m.type==='dom-sync' && m.regions.map)auditSent.push(data.length);
        return native.call(this,data);
      };
    }''')
    samples, stalls = [], []
    with ThreadPoolExecutor(max_workers=1) as executor:
        for i in range(60):
            if test_server_info['can_block'] and i in (10, 40):
                stalls.append(executor.submit(lambda: urllib.request.urlopen(
                    test_server_info['url']+'/audit/block-parent', timeout=8).read()))
            started = control.evaluate('''i=>{
              const map=document.getElementById('map'),tip=document.querySelector('body>.map-tooltip:not(#remote-hover-tooltip)');
              const at=Date.now(),r=map.getBoundingClientRect();
              map.dispatchEvent(new PointerEvent('pointermove',{bubbles:true,pointerType:'mouse',buttons:0,
                clientX:r.left+r.width*.5,clientY:r.top+r.height*.5}));
              tip.innerHTML=`<strong>consistency-${i}</strong>`;tip.style.display='block';
              // Real structural snapshots, containing the national polygons,
              // compete with input. Only test DOM metadata is changed.
              if(i%8===0){let g=document.getElementById('bulk-probe');
                if(!g){g=document.createElementNS('http://www.w3.org/2000/svg','g');g.id='bulk-probe';document.querySelector('#map svg.app-svg').appendChild(g);}
                g.setAttribute('data-audit-revision',String(i));}
              return at;
            }''', i)
            display.wait_for_function('i=>auditPaints.some(r=>r.i===i && r.paint!==null)', arg=i, timeout=3000)
            row = display.evaluate('i=>auditPaints.find(r=>r.i===i)', i)
            samples.append({'i': i, 'dom_ms': row['dom']-started, 'paint_ms': row['paint']-started})
            control.wait_for_timeout(60)
        for task in stalls:
            assert json.loads(task.result()) == {'blocked_ms': 2000}
    report = {'repeat':repeat,'samples': samples, 'parent_stalls': len(stalls),
              'max_ms': max(r['paint_ms'] for r in samples),
              'p95_ms': sorted(r['paint_ms'] for r in samples)[56],
              'bulk_frame_bytes': control.evaluate('auditSent'),
              'fullscreen_preserved': display.evaluate('!!document.fullscreenElement'),
              'environment': 'Two Chrome contexts on laptop; no physical tablet measurement'}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT/'browser-stress.json').write_text(json.dumps(report, indent=2))
    (OUT/f'browser-stress-{repeat}.json').write_text(json.dumps(report, indent=2))
    assert report['bulk_frame_bytes'] and report['fullscreen_preserved']
    assert report['max_ms'] < 1000, report


def test_world_geometry_does_not_wait_for_optional_result_metadata(browser, readonly_server):
    context = browser.new_context()
    try:
        page = context.new_page()
        page.goto(readonly_server+'/?office=SENATE', wait_until='domcontentloaded')
        page.wait_for_function('typeof worldMapData==="function" && nationalLayer.selectAll("path").size()>40')
        page.evaluate('async()=>{await Promise.all([fetchWorldGeojson(),fetchWorldLakesGeojson()]);}')
        result = page.evaluate('''async()=>{
          usElectionSummary=null;bcResults=null;worldMetadataRequest=null;
          fetchUsElectionSummary=()=>new Promise(()=>{});fetchBcResults=()=>new Promise(()=>{});
          const started=performance.now();backToWorldMap();
          await worldMapData();await new Promise(r=>requestAnimationFrame(r));
          return {ms:performance.now()-started,paths:worldLayer.selectAll('path').size()};
        }''')
        assert result['ms'] < 1000 and result['paths'] > 100, result
    finally:
        context.close()


def test_unchanged_paths_do_not_clone_the_map(pair):
    display, page = pair
    display.wait_for_function('document.querySelectorAll(".state-path[data-remote-node]").length>40')
    result = page.evaluate('''async()=>{
          const map=document.getElementById('map'),g=document.createElementNS('http://www.w3.org/2000/svg','g');
          g.id='noop-path';g.setAttribute('d','M0 0L1 1Z');document.querySelector('#map svg.app-svg').appendChild(g);
          const meaningful=r=>r.type!=='attributes' || r.oldValue!==r.target.getAttribute(r.attributeName);
          const quiet=()=>new Promise((resolve,reject)=>{
            let timer;const observer=new MutationObserver(rs=>{if(rs.some(meaningful))reset();});
            const reset=()=>{clearTimeout(timer);timer=setTimeout(()=>{observer.disconnect();clearTimeout(limit);resolve();},350);};
            const limit=setTimeout(()=>{observer.disconnect();clearTimeout(timer);reject(Error('Map did not settle'));},5000);
            observer.observe(map,{subtree:true,childList:true,attributes:true,attributeOldValue:true});reset();
          });
          for(let attempt=0;attempt<5;attempt++){
            await quiet();let other=false,count=0;
            const observer=new MutationObserver(rs=>{if(rs.some(r=>meaningful(r) && !(r.target===g && r.attributeName==='d')))other=true;});
            observer.observe(map,{subtree:true,childList:true,attributes:true,attributeOldValue:true});
            const clone=map.cloneNode;map.cloneNode=function(...args){count++;return clone.apply(this,args);};
            try{for(let i=0;i<100;i++)g.setAttribute('d','M0 0L1 1Z');await new Promise(r=>setTimeout(r,160));}
            finally{map.cloneNode=clone;observer.disconnect();}
            if(!other)return count;
          }throw Error('No interval without an unrelated map update');
    }''')
    assert result == 0


def test_direct_port_failure_falls_back_to_compatible_broadcast(browser, readonly_server):
    contexts = []
    try:
        pages = []
        # Refuse the direct port on both pages. Existing same-origin URLs
        # must bridge to the same rooms, rather than creating split sessions.
        refused = free_port()
        for role, key in [('display','electionTerminalRemoteDisplayRoom'),('control','electionTerminalRemoteControlRoom')]:
            context = browser.new_context(viewport={'width': 1200, 'height': 850})
            contexts.append(context)
            context.add_init_script(f"sessionStorage.setItem('{key}','FALLBACKTEST')")
            context.add_init_script(f"Object.defineProperty(window,'REMOTE_RELAY_PORT',{{get:()=>{refused},set:()=>{{}}}})")
            page = context.new_page()
            pages.append(page)
            page.goto(readonly_server+'/?office=SENATE', wait_until='domcontentloaded')
        display, control = pages
        display.wait_for_function('document.querySelectorAll(".state-path[data-remote-node]").length>40', timeout=60000)
        control.evaluate('''()=>{const t=document.querySelector('body>.map-tooltip:not(#remote-hover-tooltip)');
          t.innerHTML='<strong>Compatible fallback</strong>';t.style.display='block';}''')
        display.wait_for_function('document.getElementById("remote-hover-tooltip").textContent.includes("Compatible fallback")')
    finally:
        for context in contexts:
            context.close()


def test_worker_restart_recovers_direct_transport_and_fullscreen(pair, test_server_info):
    if not test_server_info['can_block']:
        pytest.skip('worker restart is only performed on the owned test server')
    display, control = pair
    port=control.evaluate('window.REMOTE_RELAY_PORT')
    for page in (display,control):
        page.evaluate('''() => {
          window.recoveryUrls=[];const send=WebSocket.prototype.send;
          WebSocket.prototype.send=function(data){
            const m=JSON.parse(data);recoveryUrls.push({url:this.url,type:m.type});return send.call(this,data);
          };
        }''')
    with urllib.request.urlopen(test_server_info['url']+'/audit/restart-relay',timeout=15) as response:
        assert json.load(response)['ready']
    control.wait_for_function('port=>recoveryUrls.some(r=>r.url.includes(`:${port}/`) && r.type==="dom-sync")',arg=port,timeout=30000)
    display.wait_for_function('port=>recoveryUrls.some(r=>r.url.includes(`:${port}/`) && r.type==="request-sync")',arg=port,timeout=30000)
    control.evaluate('''() => {const t=document.querySelector('body>.map-tooltip:not(#remote-hover-tooltip)');
      t.innerHTML='<strong>Recovered direct transport</strong>';t.style.display='block';}''')
    display.wait_for_function('document.getElementById("remote-hover-tooltip").textContent.includes("Recovered direct transport")')
    assert display.evaluate('!!document.fullscreenElement')


def test_snapshot_reuses_geometry_and_still_applies_new_structure(pair):
    display,control=pair
    display.wait_for_function('document.querySelectorAll(".state-path[data-remote-node]").length>40')
    control.evaluate('''()=>{
      const g=document.createElementNS('http://www.w3.org/2000/svg','g');g.id='geometry-reuse';
      const p=document.createElementNS(g.namespaceURI,'path');p.id='reuse-path';p.setAttribute('d','M0 0L10 0L10 10Z');g.appendChild(p);
      document.querySelector('#map svg.app-svg').appendChild(g);
    }''')
    display.locator('#reuse-path').wait_for(state='attached')
    display.evaluate('window.reuseSvg=document.querySelector("svg.app-svg");window.reusePath=document.getElementById("reuse-path")')
    control.evaluate('''()=>{
      document.getElementById('geometry-reuse').setAttribute('data-snapshot','second');
      document.getElementById('reuse-path').setAttribute('fill','#123456');
    }''')
    display.wait_for_function('document.getElementById("geometry-reuse").getAttribute("data-snapshot")==="second"')
    assert display.evaluate('reuseSvg===document.querySelector("svg.app-svg") && reusePath===document.getElementById("reuse-path")')
    control.evaluate('document.getElementById("reuse-path").setAttribute("stroke","#abcdef")')
    display.wait_for_function('document.getElementById("reuse-path").getAttribute("stroke")==="#abcdef"')
    control.evaluate('''()=>{const c=document.createElementNS('http://www.w3.org/2000/svg','circle');c.id='new-geometry';document.getElementById('geometry-reuse').appendChild(c);}''')
    display.locator('#new-geometry').wait_for(state='attached')
    assert display.evaluate('!!document.fullscreenElement')


def test_pause_restores_original_country_controls_after_snapshot_reuse(pair):
    display,control=pair
    display.evaluate('window.originalSettings=document.getElementById("settings-btn");window.originalCalendar=document.getElementById("calendar-btn")')
    control.evaluate('''async()=>{await worldMapData();backToWorldMap();enterDenmarkFromWorld();}''')
    display.wait_for_function('document.getElementById("app-layout").classList.contains("denmark-mode")')
    control.wait_for_function('denmarkLayer.selectAll("path").size()>0')
    control.evaluate('document.querySelector("#map svg.app-svg").setAttribute("data-refresh","pause-test")')
    display.wait_for_function('document.querySelector("#map svg.app-svg").getAttribute("data-refresh")==="pause-test"')
    assert display.evaluate('originalSettings===document.getElementById("settings-btn") && originalCalendar===document.getElementById("calendar-btn")')
    display.locator('#calendar-btn').click()
    display.locator('#calendar-overlay').wait_for(state='visible')
    display.evaluate('CalendarUi.close()')
    display.locator('#settings-btn').click()
    display.locator('#remote-toggle-btn').click()
    display.wait_for_function('activeCountryMap==="denmark" && mode==="country"')
    display.locator('#back-button').click()
    display.wait_for_function('showingWorld===true')
    assert control.evaluate('activeCountryMap==="denmark" && !showingWorld')


def test_duplicate_world_summaries_share_one_request(browser, readonly_server):
    context=browser.new_context()
    try:
        page=context.new_page()
        page.goto(readonly_server+'/?office=SENATE',wait_until='domcontentloaded')
        page.wait_for_function('typeof fetchUsElectionSummary==="function"')
        result=page.evaluate('''async()=>{
          const actual=await fetchUsElectionSummary(),original=window.fetch;let requests=0;
          usElectionSummary=null;usElectionSummaryRequest=null;
          window.fetch=(url,...args)=>{
            if(String(url)==='/api/world/us-election-summary'){
              requests++;return new Promise(resolve=>setTimeout(()=>resolve(new Response(JSON.stringify(actual))),80));
            }return original(url,...args);
          };
          try{const rows=await Promise.all([fetchUsElectionSummary(),fetchUsElectionSummary(),fetchUsElectionSummary()]);
            return {requests,same:rows.every(r=>r===rows[0]),unchanged:JSON.stringify(rows[0])===JSON.stringify(actual)};
          }finally{window.fetch=original;}
        }''')
        assert result=={'requests':1,'same':True,'unchanged':True}
    finally:
        context.close()


def test_unselected_state_uses_existing_boundaries_without_an_empty_results_request(browser, readonly_server):
    context=browser.new_context()
    try:
        page=context.new_page()
        page.goto(readonly_server+'/?office=SENATE',wait_until='domcontentloaded')
        page.wait_for_function('typeof fetchElectionSubdivisions==="function"')
        report=page.evaluate('''async()=>{
          const original=window.fetch,requests=[];
          window.fetch=(url,...args)=>{requests.push(String(url));return original(url,...args);};
          try{const g=await fetchElectionSubdivisions('26',null,false);
            return {count:g.features.length,empty:g.features.every(f=>f.properties.has_results===false),
              named:g.features.every(f=>f.properties.fips && f.properties.name),requests};
          }finally{window.fetch=original;}
        }''')
        assert report['count']==83 and report['empty'] and report['named']
        assert not any('/counties.geojson' in url for url in report['requests'])
    finally:
        context.close()
