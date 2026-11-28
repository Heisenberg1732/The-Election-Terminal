"""Pair through the QR link, including an origin different from the display."""
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, urlunsplit

import pytest
from playwright.sync_api import sync_playwright

CHROME='C:/Program Files/Google/Chrome/Application/chrome.exe'
OUT=Path(__file__).resolve().parents[2]/'output/audits/qr_pairing_2026-11-12'


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as p:
        b=p.chromium.launch(executable_path=CHROME)
        yield b
        b.close()


def info_for(server, request_url):
    room=parse_qs(urlsplit(request_url).query)['room'][0]
    parts=urlsplit(server)
    alternate='localhost' if parts.hostname=='127.0.0.1' else '127.0.0.1'
    other=urlunsplit((parts.scheme,f'{alternate}:{parts.port}', '/',f'remote={room}',''))
    return dict(reachable=True,controllers=0,options=[
        dict(host=alternate,kind='tailscale',label='Tailscale',url=other),
        dict(host=parts.hostname,kind='wifi',label='Same Wi-Fi',url=server+'/?remote='+room)],url=other)


def prepare(page, server):
    page.goto(server+'/?office=SENATE',timeout=90000)
    page.wait_for_function('typeof toggleRemoteBroadcast === "function" && typeof qrcode === "function" && document.querySelectorAll(".state-path").length > 40',timeout=60000)
    page.evaluate('''() => {
      const original=qrcode;
      window.qrcode=(...args)=>{const qr=original(...args),add=qr.addData;
        qr.addData=value=>{window.qrEncodedValue=value;return add.call(qr,value);};return qr;};
    }''')


def test_scanned_link_pairs_across_hosts_and_preserves_fullscreen(browser,server):
    dc=browser.new_context(viewport=dict(width=1440,height=1000))
    cc=browser.new_context(viewport=dict(width=1024,height=768),has_touch=True,is_mobile=True)
    errors=[]
    try:
        display,control=dc.new_page(),cc.new_page()
        for p in (display,control):p.on('pageerror',lambda e:errors.append(str(e)))
        if not os.environ.get('ELECTION_QR_REAL_NETWORK'):
            # Portable regression: same server, two real hostnames. The actual
            # Tailscale interface can be exercised on a bound isolated server.
            def portable(route):
                info=info_for(server,route.request.url)
                actual=route.fetch().json()
                info['controllers']=actual['controllers']
                route.fulfill(json=info)
            display.route('**/api/remote/join-info?*',portable)
        prepare(display,server)
        display.locator('#fullscreen-btn').click()
        display.wait_for_function('!!document.fullscreenElement')
        display.evaluate('window.qrSameDocument=123;toggleRemoteBroadcast()')
        display.locator('#remote-qr-modal svg').wait_for()
        link=display.locator('.remote-qr-link').inner_text()
        assert display.evaluate('qrEncodedValue')==link
        assert urlsplit(link).hostname!=urlsplit(server).hostname
        if os.environ.get('ELECTION_QR_REAL_NETWORK'):
            assert display.locator('.remote-qr-route select').input_value()=='0'
            assert 'Tailscale' in display.locator('.remote-qr-route select option').first.inner_text()
        OUT.mkdir(parents=True,exist_ok=True)
        display.locator('#remote-qr-modal').screenshot(path=str(OUT/'qr-tailscale.png'))
        control.goto(link,timeout=90000)
        control.wait_for_function('sessionStorage.getItem("electionTerminalRemoteControlRoom") && document.querySelector("#remote-status:not(.connecting):not(.hidden)")?.textContent === "Live"',timeout=30000)
        assert display.evaluate('sessionStorage.getItem("electionTerminalRemoteDisplayRoom")')==control.evaluate('sessionStorage.getItem("electionTerminalRemoteControlRoom")')
        display.locator('#remote-qr-modal').wait_for(state='detached',timeout=15000)
        control.wait_for_function('typeof enterUnitedStatesFromWorld === "function"',timeout=30000)
        control.evaluate('enterUnitedStatesFromWorld()')
        control.wait_for_function('!showingWorld && mode === "national" && document.querySelectorAll(".state-path").length > 40')
        control.wait_for_function('!document.querySelector(".map-view-ghost,.map-navigation-mask")')
        control.wait_for_timeout(800)
        control.evaluate('''() => [...document.querySelectorAll('.state-path')].find(n=>n.__data__.properties.fips==='26')
            .dispatchEvent(new MouseEvent('click',{bubbles:true}))''')
        control.wait_for_function('currentStateFips === "26"',timeout=15000)
        display.wait_for_function('location.pathname.startsWith("/state/26")',timeout=30000)
        assert display.evaluate('window.qrSameDocument')==123
        assert display.evaluate('!!document.fullscreenElement')
        assert not errors,errors
        (OUT/'real-pairing.json').write_text(json.dumps(dict(server=server,joined=link,fullscreen=True,mirrored_state='26',errors=errors),indent=2))
    except Exception:
        diagnostic={'errors':errors}
        for name,p in [('display',display),('control',control)]:
            diagnostic[name]=p.evaluate('''() => ({path:location.pathname+location.search,
                role:sessionStorage.getItem('electionTerminalRemoteControlRoom')?'control':'display',
                status:document.getElementById('remote-status')?.outerHTML,world:showingWorld,
                state:currentStateFips,mode,body:document.body.innerText.slice(-1500)})''')
            p.screenshot(path=str(OUT/(name+'-diagnostic.png')))
        (OUT/'pair-diagnostic.json').write_text(json.dumps(diagnostic,indent=2))
        raise
    finally:
        cc.close()
        dc.close()


def test_address_switch_rebuilds_qr_and_keeps_same_room(browser,server):
    context=browser.new_context()
    try:
        page=context.new_page()
        page.route('**/api/remote/join-info?*',lambda r:r.fulfill(json=info_for(server,r.request.url)))
        prepare(page,server)
        page.evaluate('toggleRemoteBroadcast()')
        page.locator('#remote-qr-modal svg').wait_for()
        original=page.locator('.remote-qr-link').inner_text()
        page.locator('.remote-qr-route select').select_option('1')
        alternate=page.locator('.remote-qr-link').inner_text()
        assert alternate!=original and parse_qs(urlsplit(alternate).query)==parse_qs(urlsplit(original).query)
        assert page.evaluate('qrEncodedValue')==alternate
        assert 'same Wi-Fi' in page.locator('.remote-qr-how').inner_text()
    finally:context.close()


def test_failed_address_lookup_has_working_retry(browser,server):
    context=browser.new_context()
    try:
        page=context.new_page();calls=[]
        def respond(route):
            calls.append(route.request.url)
            if len(calls)==1:route.abort('failed')
            else:route.fulfill(json=info_for(server,route.request.url))
        page.route('**/api/remote/join-info?*',respond)
        prepare(page,server)
        page.evaluate('toggleRemoteBroadcast()')
        page.get_by_role('button',name='Retry',exact=True).wait_for()
        page.get_by_role('button',name='Retry',exact=True).click()
        page.locator('#remote-qr-modal svg').wait_for()
        assert 'Waiting for your tablet' in page.locator('.remote-qr-status').inner_text()
        assert len(calls)==2
    finally:context.close()


def test_closed_dialog_aborts_pending_lookup_and_does_not_reopen(browser,server):
    context=browser.new_context()
    try:
        page=context.new_page();pending=[];failed=[]
        page.on('requestfailed',lambda r:failed.append(r.url))
        page.route('**/api/remote/join-info?*',lambda r:pending.append(r))
        prepare(page,server)
        page.evaluate('toggleRemoteBroadcast()')
        page.get_by_role('dialog',name='Connect your device').wait_for()
        page.wait_for_timeout(150)
        page.get_by_role('button',name='Close',exact=True).click()
        page.wait_for_timeout(300)
        assert page.locator('#remote-qr-modal').count()==0
        assert any('/api/remote/join-info' in url for url in failed)
    finally:context.close()
