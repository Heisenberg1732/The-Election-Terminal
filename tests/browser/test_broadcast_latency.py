"""Real sockets: animation arrives before it settles, without replacing SVG."""
from tests.browser.test_metternich import browser


def test_map_frames_stream_and_structural_resync_preserves_fullscreen(browser, server):
    dc=browser.new_context(viewport={"width":1440,"height":1000})
    cc=browser.new_context(viewport={"width":1024,"height":768})
    errors=[]
    try:
        display, control=dc.new_page(),cc.new_page()
        for page in (display,control):
            page.on("pageerror",lambda e:errors.append(str(e)))
        display.goto(server+"/?office=MARGIN_MAP")
        display.wait_for_function('nationalLayer.selectAll("path").size()>40')
        display.locator('#settings-btn').click()
        display.locator('#remote-toggle-btn').click()
        display.wait_for_function('sessionStorage.getItem("electionTerminalRemoteDisplayRoom")')
        room=display.evaluate('sessionStorage.getItem("electionTerminalRemoteDisplayRoom")')
        control.goto(server+"/?office=MARGIN_MAP&remote="+room)
        control.wait_for_function('nationalLayer.selectAll("path").size()>40')
        display.wait_for_function('document.querySelector("[data-remote-node]")')
        display.locator('#fullscreen-btn').click()
        control.wait_for_function('!document.querySelector(".map-view-ghost,.map-navigation-mask")')
        control.wait_for_timeout(1000)  # finish the join/resync and initial view animation
        display.evaluate('''window.originalSvg=document.querySelector('#map svg');window.frames=[];
          new MutationObserver(rs=>{for(const r of rs)if(r.type==='attributes' && r.attributeName==='transform')window.frames.push(Date.now());})
          .observe(document.getElementById('map'),{subtree:true,childList:true,attributes:true});''')
        timing=control.evaluate('''async()=>{const g=document.querySelector('#map svg g');const start=Date.now();
          for(let i=0;i<30;i++){g.setAttribute('transform',`translate(${i},0)`);await new Promise(r=>setTimeout(r,16));}
          return {start,end:Date.now()};}''')
        display.wait_for_function('document.querySelector("#map svg g").getAttribute("transform")==="translate(29,0)"')
        seen=display.evaluate('window.frames')
        assert seen and min(seen)<timing['end']
        assert display.evaluate("originalSvg===document.querySelector('#map svg')")
        # A structural replacement establishes a new revision; subsequent
        # small updates must reach the new nodes, not detached old nodes.
        control.evaluate('''const r=document.createElementNS('http://www.w3.org/2000/svg','rect');
          r.id='latency-test';r.setAttribute('width','10');document.querySelector('#map svg').appendChild(r);''')
        display.locator('#latency-test').wait_for(state='attached')
        control.evaluate("document.getElementById('latency-test').setAttribute('fill','#123456')")
        display.wait_for_function("document.getElementById('latency-test').getAttribute('fill')==='#123456'")
        assert display.evaluate('!!document.fullscreenElement')
        assert not errors
    finally:
        cc.close();dc.close()


def test_prefetch_shares_requests_and_never_paints_old_counties(browser, server):
    context=browser.new_context()
    try:
        page=context.new_page()
        page.goto(server+'/?office=MARGIN_MAP')
        page.wait_for_function('nationalLayer.selectAll("path").size()>40')
        page.evaluate("async()=>{await fetchNavigationGeometry('counties:48');}")
        result=page.evaluate('''async()=>{
          const original=window.fetch, paint=renderCounties,requests=[];let paints=0;
          window.fetch=async(url,...args)=>{
            if(!String(url).startsWith('/api/state/48/'))return original(url,...args);
            requests.push(String(url));await new Promise(r=>setTimeout(r,50));
            return new Response(JSON.stringify(String(url).endsWith('/races')?[]:{features:[]}));};
          renderCounties=()=>paints++;
          try {
            await Promise.all([loadCounties('48',null,false),loadCounties('48',null,false),fetchAndCacheRaces('48'),fetchAndCacheRaces('48')]);
            mode='state';currentStateFips='48';selectedRaceId=123;
            const old=loadCounties('48',123);currentStateFips='13';selectedRaceId=456;await old;
            return {requests,paints};
          }finally{window.fetch=original;renderCounties=paint;}
        }''')
        assert result['paints']==0
        assert len(result['requests'])==2, result
        assert sum(url.endswith('/races') for url in result['requests'])==1
        assert sum('race_id=123' in url for url in result['requests'])==1
    finally:
        context.close()


def test_house_overviews_survive_rapid_state_switch(browser,server):
    context=browser.new_context()
    try:
        page=context.new_page();errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.goto(server+'/?office=HOUSE')
        page.wait_for_function('nationalLayer.selectAll("path").size()>40',timeout=60000)
        page.evaluate("enterHouseView('48','Texas')")
        page.wait_for_function("countyLayer.selectAll('path.district-path').size()===38")
        page.evaluate('''async()=>{
          const original=window.fetch;window.fetch=(...args)=>original(...args).then(response=>String(args[0]).includes('/06/districts/geometry')
            ?new Promise(resolve=>setTimeout(()=>resolve(response),750)):response);
          try{const old=enterHouseView('06','California');await enterHouseView('36','New York');await old;}
          finally{window.fetch=original;}
        }''')
        assert page.evaluate("currentStateFips==='36' && countyLayer.selectAll('path.district-path').data().every(d=>d.properties.fips.startsWith('36'))")
        assert page.locator('#district-list li').count()==26
        assert not errors
    finally:
        context.close()


def test_coalesced_county_refresh_paints_latest_view_and_revalidates_next_batch(browser,server):
    context=browser.new_context()
    try:
        page=context.new_page();page.goto(server+'/?office=MARGIN_MAP')
        page.wait_for_function('nationalLayer.selectAll("path").size()>40')
        page.evaluate("async()=>{await fetchNavigationGeometry('counties:48');}")
        result=page.evaluate('''async()=>{
          const original=window.fetch,paint=renderCounties;const resolve=[],painted=[];
          window.fetch=(url,...args)=>String(url).startsWith('/api/state/48/counties.geojson?race_id=123')
            ?new Promise(done=>resolve.push(n=>done(new Response(JSON.stringify({features:[],revision:n}))))):original(url,...args);
          renderCounties=data=>painted.push(data.revision);
          mode='state';currentStateFips='48';selectedRaceId=123;
          try{
            const old=loadCounties('48',123),fresh=loadCounties('48',123);
            // Both callers share one in-flight request. Only the newer view
            // paints it; a subsequent refresh must still fetch the next batch.
            if(resolve.length!==1)throw new Error('Duplicate county request');
            resolve[0](1);await Promise.all([old,fresh]);
            const next=loadCounties('48',123);resolve[1](2);await next;
            return {painted,cached:countyGeojsonCache['48:123'].revision,requests:resolve.length};
          }finally{window.fetch=original;renderCounties=paint;}
        }''')
        assert result==dict(painted=[1,1,2],cached=2,requests=2)
    finally:
        context.close()
