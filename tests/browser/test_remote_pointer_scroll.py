# ruff: noqa: F811
"""Real sockets, different viewports, ordinary S Pen/mouse and native scrolling."""
import pytest
from tests.browser.test_metternich import browser  # noqa: F401
from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401


@pytest.fixture
def pair(browser, readonly_server):
    dc=browser.new_context(viewport={'width':1440,'height':1000})
    cc=browser.new_context(viewport={'width':1024,'height':768},has_touch=True,is_mobile=True)
    dc.add_init_script("sessionStorage.setItem('electionTerminalRemoteDisplayRoom','POINTERSCROLL')")
    cc.add_init_script("sessionStorage.setItem('electionTerminalRemoteControlRoom','POINTERSCROLL')")
    display,control=dc.new_page(),cc.new_page()
    errors=[]
    try:
        for page in (display,control):
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.add_init_script('''window.sentInteractions=[];
              const send=WebSocket.prototype.send;WebSocket.prototype.send=function(data){
                if(this.url.includes('/ws/remote/')){try{sentInteractions.push(JSON.parse(data).type);}catch{}}
                return send.call(this,data);
              };''')
            page.goto(readonly_server+'/?office=SENATE',wait_until='domcontentloaded')
            page.wait_for_function('typeof nationalLayer!=="undefined" && nationalLayer.selectAll("path").size()>40')
        display.wait_for_function('document.querySelector("#map [data-remote-node]")')
        display.locator('#fullscreen-btn').click()
        yield display,control
        assert not errors
    finally:
        cc.close()
        dc.close()


def test_pen_arrow_without_tool_and_mouse_in_reverse_preserve_fullscreen_and_ink(pair):
    display,control=pair
    display.evaluate('window.remoteSyncLogicalPath=()=>"/stale-local-map"')
    control.evaluate('''() => {
      const map=document.querySelector('#map'),r=map.getBoundingClientRect();
      window.originalInk=penStrokes.length;
      map.dispatchEvent(new PointerEvent('pointermove',{bubbles:true,pointerType:'pen',buttons:0,pressure:0,
        clientX:r.left+r.width*.65,clientY:r.top+r.height*.4}));
    }''')
    display.wait_for_function('!document.querySelector("#remote-pointer").hidden')
    assert control.locator('#remote-pointer').is_visible()
    assert display.evaluate('''() => {
      const r=document.querySelector('#map').getBoundingClientRect(),p=document.querySelector('#remote-pointer').getBoundingClientRect();
      return Math.abs((p.left-r.left)/r.width-.65)<.002 && Math.abs((p.top-r.top)/r.height-.4)<.002;
    }''')
    assert control.evaluate('penStrokes.length===originalInk && !currentPenTool')
    display.mouse.move(200,30)
    control.wait_for_function('!document.querySelector("#remote-pointer").hidden')
    assert display.evaluate('document.fullscreenElement!==null')
    control.evaluate('window.dispatchEvent(new Event("blur"))')
    display.wait_for_function('document.querySelector("#remote-pointer").hidden')
    assert display.evaluate('sentInteractions.filter(t=>t==="dom-sync").length===0')


def test_native_panel_and_nested_horizontal_scrolling_survive_resync(pair):
    display,control=pair
    control.evaluate('''() => {
      appLayout.classList.add('state-mode');
      document.querySelector('#county-panel').innerHTML=`<div id="scroll-test" style="height:160px;overflow:auto"><div style="width:1200px;height:1200px">Nested content</div></div><div style="height:2400px">Panel content</div>`;
    }''')
    display.locator('#scroll-test').wait_for(state='visible')
    control.evaluate('''() => {
      const panel=document.querySelector('#county-panel');panel.scrollTop=(panel.scrollHeight-panel.clientHeight)*.55;
      const nested=document.querySelector('#scroll-test');nested.scrollLeft=(nested.scrollWidth-nested.clientWidth)*.4;
      nested.scrollTop=(nested.scrollHeight-nested.clientHeight)*.6;
    }''')
    condition='''() => {
      const p=document.querySelector('#county-panel'),n=document.querySelector('#scroll-test');
      return n && Math.abs(p.scrollTop/(p.scrollHeight-p.clientHeight)-.55)<.005
        && Math.abs(n.scrollLeft/(n.scrollWidth-n.clientWidth)-.4)<.005
        && Math.abs(n.scrollTop/(n.scrollHeight-n.clientHeight)-.6)<.005;
    }'''
    display.wait_for_function(condition)
    control.evaluate('document.querySelector("#county-panel").appendChild(document.createElement("span"))')
    display.wait_for_function(condition)
    display.reload(wait_until='domcontentloaded')
    try:
        display.wait_for_function(condition)
    except Exception as error:
        read='''() => ({page:location.href,layout:document.querySelector('#app-layout').className,values:['county-panel','scroll-test'].map(id=>{
          const e=document.getElementById(id);return e && {id,top:e.scrollTop,left:e.scrollLeft,height:e.clientHeight,sh:e.scrollHeight,width:e.clientWidth,sw:e.scrollWidth};})})'''
        raise AssertionError({'display':display.evaluate(read),'controller':control.evaluate(read)}) from error
    assert display.evaluate('!sentInteractions.includes("scroll-sync")')


def test_whole_page_scrolling_follows_tablet(pair):
    display,control=pair
    for page in (display,control):
        page.evaluate('''() => { document.documentElement.style.overflow='auto';document.body.style.height='3000px';document.body.style.overflow='visible'; }''')
    control.evaluate('window.scrollTo(0,(document.scrollingElement.scrollHeight-innerHeight)*.5)')
    display.wait_for_function('Math.abs(document.scrollingElement.scrollTop/(document.scrollingElement.scrollHeight-innerHeight)-.5)<.005')
    assert display.evaluate('document.fullscreenElement!==null')
