"""Actual socket delivery during continuous redraws and stale inset requests."""
import json
from pathlib import Path

from tests.browser.test_metternich import browser  # noqa: F401
from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401
from tests.browser.test_remote_pointer_scroll import pair  # noqa: F401


def test_structural_changes_do_not_wait_for_animation_to_stop(pair):
    display, control = pair
    display.wait_for_function('document.querySelector("#map [data-remote-node]")')
    control.wait_for_timeout(300)
    display.evaluate('''() => {
      window.handoffPaints=[];
      new MutationObserver(()=>{
        const node=document.getElementById('broadcast-handoff');
        const stamp=Number(node?.textContent);
        if(!stamp || handoffPaints.some(p=>p.stamp===stamp))return;
        const row={stamp,dom:Date.now()};handoffPaints.push(row);
        requestAnimationFrame(()=>requestAnimationFrame(()=>{row.paint=Date.now()}));
      }).observe(document.getElementById('map'),{subtree:true,childList:true,characterData:true});
    }''')
    timing=control.evaluate('''async()=>{
      const node=document.createElementNS('http://www.w3.org/2000/svg','text');
      node.id='broadcast-handoff';document.querySelector('#map svg').appendChild(node);
      const start=Date.now();
      for(let i=0;i<35;i++){
        node.textContent=String(Date.now());await new Promise(r=>setTimeout(r,20));
      }
      return {start,end:Date.now(),last:node.textContent};
    }''')
    display.wait_for_function('(last)=>document.getElementById("broadcast-handoff")?.textContent===last',arg=timing['last'])
    display.wait_for_function('handoffPaints.some(p=>p.paint)')
    rows=display.evaluate('handoffPaints.filter(p=>p.paint)')
    assert min(row['paint'] for row in rows)<timing['end'], rows
    delays=sorted(row['paint']-row['stamp'] for row in rows)
    assert delays[-1]<1000,delays
    out=Path('output/audits/broadcast_international_2026-12-02');out.mkdir(parents=True,exist_ok=True)
    (out/'delivery.json').write_text(json.dumps({'environment':'Two local Chrome contexts, actual same-origin WebSockets; not a tablet/WAN measurement','samples':len(delays),'median_ms':delays[len(delays)//2],'max_ms':max(delays)},indent=2),encoding='utf-8')


def test_hidden_geometry_not_cloned_and_reveals_correctly(pair):
    display, control = pair
    control.evaluate('''() => {
      window.deepMapClones=0;const clone=Node.prototype.cloneNode;
      Node.prototype.cloneNode=function(deep){if(deep && this.id==='map')deepMapClones++;return clone.call(this,deep)};
      const ns='http://www.w3.org/2000/svg',g=document.createElementNS(ns,'g');
      g.id='broadcast-hidden';g.style.display='none';
      for(let i=0;i<200;i++){const r=document.createElementNS(ns,'rect');r.setAttribute('width','2');g.appendChild(r)}
      document.querySelector('#map svg').appendChild(g);
    }''')
    display.wait_for_function('document.getElementById("broadcast-hidden")')
    assert display.locator('#broadcast-hidden rect').count()==0
    assert control.evaluate('deepMapClones')==0
    control.evaluate('document.getElementById("broadcast-hidden").style.display=""')
    display.wait_for_function('document.querySelectorAll("#broadcast-hidden rect").length===200')
    control.evaluate('document.querySelector("#broadcast-hidden rect").setAttribute("fill","#123456")')
    display.wait_for_function('document.querySelector("#broadcast-hidden rect").getAttribute("fill")==="#123456"')
    assert display.evaluate('!!document.fullscreenElement')


def test_late_baked_insets_never_restore_old_boxes(browser, readonly_server):
    page=browser.new_page(reduced_motion='reduce')
    try:
        page.goto(readonly_server,wait_until='domcontentloaded')
        page.wait_for_function('typeof renderBakedInsets==="function"')
        assert page.evaluate('''async()=>{
          enterPeruFromWorld();await fetchPeruGeojson();await new Promise(r=>setTimeout(r,100));
          const layer=peruLayer,feature={type:'Feature',id:'test',geometry:{type:'Polygon',coordinates:[[[0,0],[0,1],[1,1],[1,0],[0,0]]]},properties:{}};
          let release;
          const spec=label=>({key:label,kind:'region',label,pathClass:'audit-inset',loadFeatures:()=>Promise.resolve([feature]),fill:()=> '#123456',tooltipHtml:()=>'',onSelect:()=>{}});
          const box=x=>[{x,y:0,w:50,h:40}];
          const delayed=spec('Old');delayed.loadFeatures=()=>new Promise(r=>release=r);
          renderBakedInsets(layer,box(0),[delayed]);
          clearBakedInsets(layer);release([feature]);await new Promise(r=>setTimeout(r,0));
          if(layer.selectAll('g.baked-inset-layer').size())throw Error('Cleared inset came back');
          renderBakedInsets(layer,box(0),[delayed]);
          renderBakedInsets(layer,box(90),[spec('Current')]);
          await new Promise(r=>setTimeout(r,0));release([feature]);await new Promise(r=>setTimeout(r,0));
          const current=layer.select('text.baked-inset-label').text();
          const x=layer.select('rect.baked-inset-frame').attr('x');
          renderBakedInsets(layer,box(0),[delayed]);backToWorldMap();release([feature]);
          await new Promise(r=>setTimeout(r,0));
          return current==='Current' && x==='90' && layer.select('text.baked-inset-label').text()==='Current';
        }''')
    finally:
        page.close()


def test_country_geometry_shares_inflight_and_retries_failures(browser, readonly_server):
    page=browser.new_page(reduced_motion='reduce')
    try:
        page.goto(readonly_server,wait_until='domcontentloaded')
        page.wait_for_function('typeof fetchCountryGeometry==="function"')
        result=page.evaluate('''async()=>{
          const native=window.fetch;let requests=0,fail=true;
          window.fetch=async url=>{requests++;await new Promise(r=>setTimeout(r,20));
            return new Response(JSON.stringify({type:'FeatureCollection',features:[]}),{status:fail?503:200})};
          try{
            await Promise.allSettled([fetchCountryGeometry('audit.geojson'),fetchCountryGeometry('audit.geojson')]);
            fail=false;const [a,b]=await Promise.all([fetchCountryGeometry('audit.geojson'),fetchCountryGeometry('audit.geojson')]);
            return {requests,same:a===b,pending:countryGeometryRequests.size};
          }finally{window.fetch=native}
        }''')
        assert result=={'requests':2,'same':True,'pending':0}
    finally:
        page.close()


def test_late_corner_placement_preserves_zoomed_insets(browser, readonly_server):
    page=browser.new_page(reduced_motion='reduce')
    try:
        page.goto(readonly_server,wait_until='domcontentloaded')
        page.wait_for_function('typeof settleCornerPanel==="function"')
        assert page.evaluate('''() => {
          const panel=document.createElement('div');panel.id='audit-positioned-inset';
          panel.style.cssText='position:absolute;left:73px;top:91px;width:100px;height:100px;transform:scale(.8)';
          document.getElementById('map-widget-layer').appendChild(panel);
          svg.call(zoomBehavior.transform,d3.zoomIdentity.translate(20,30).scale(2));
          const before=panel.getAttribute('style');
          settleCornerPanel(panel.id,null,[],1000,800);
          const kept=panel.getAttribute('style')===before;panel.remove();return kept;
        }''')
    finally:
        page.close()


def test_warm_international_entry_and_back_have_bounded_handoffs(browser, readonly_server):
    page=browser.new_page(viewport={'width':1440,'height':1000})
    try:
        page.goto(readonly_server,wait_until='domcontentloaded')
        page.wait_for_function('typeof enterMoroccoFromWorld==="function" && showingWorld')
        rows=page.evaluate('''async()=>{
          async function ready(predicate,label='world'){
            const start=performance.now();
            while(!predicate() || document.querySelector('.map-view-ghost,.map-navigation-mask')){
              if(performance.now()-start>10000)throw Error('Navigation did not settle: '+JSON.stringify({label,showingWorld,mode,activeCountryMap,ghost:!!document.querySelector('.map-view-ghost'),layout:appLayout.className}));
              await new Promise(requestAnimationFrame);
            }
          }
          const rows=[];
          for(const [key,enter,selector] of [
            ['peru',enterPeruFromWorld,'path.peru-region-path'],
            ['denmark',enterDenmarkFromWorld,'path.denmark-district-path'],
            ['spain',enterSpainFromWorld,'path.spain-province-path'],
            ['morocco',enterMoroccoFromWorld,'g.morocco-layer > path'],
          ]){
            enter();await ready(()=>[...document.querySelectorAll(selector)].some(p=>p.getBoundingClientRect().width>0),key);
            backToWorldMap();await ready(()=>showingWorld);
            const start=performance.now();enter();
            await ready(()=>activeCountryMap===key && [...document.querySelectorAll(selector)].some(p=>p.getBoundingClientRect().width>0),key);
            rows.push({country:key,direction:'in',ms:performance.now()-start});
            const out=performance.now();backToWorldMap();await ready(()=>showingWorld);
            rows.push({country:key,direction:'out',ms:performance.now()-out});
          }
          return rows;
        }''')
        out=Path('output/audits/broadcast_international_2026-12-02');out.mkdir(parents=True,exist_ok=True)
        (out/'map_handoffs.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
        assert all(row['ms']<1000 for row in rows),rows
    finally:
        page.close()
