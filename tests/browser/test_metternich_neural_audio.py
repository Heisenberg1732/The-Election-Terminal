# ruff: noqa: F811
from tests.browser.test_metternich import browser, page, open_panel  # noqa: F401


def test_neural_mp3_uses_correct_media_type_without_web_audio(page):
    page.route('**/api/metternich/speech',lambda route:route.fulfill(status=200,
        content_type='audio/mpeg',headers={'X-Metternich-Voice':'edge-guy'},body=b'ID3test'))
    page.evaluate('''() => {
      window.AudioContext=undefined;window.webkitAudioContext=undefined;
      window.playedType=null;
      window.Audio=class extends EventTarget {
        constructor(url){super();fetch(url).then(r=>r.blob()).then(blob=>window.playedType=blob.type);}
        play(){setTimeout(()=>this.onended?.(),50);return Promise.resolve();}
        pause(){}
      };
    }''')
    open_panel(page)
    page.locator('#metternich-test-voice').click()
    page.wait_for_function('window.playedType==="audio/mpeg"')
    assert 'Guy' in page.locator('#metternich-voice-info').inner_text()


def test_browser_fallback_chooses_american_male_and_narrator_pacing(page):
    page.route('**/api/metternich/speech',lambda route:route.fulfill(status=503,body='unavailable'))
    page.evaluate('''() => {
      window.lastNarrator=null;
      window.SpeechSynthesisUtterance=class {constructor(text){this.text=text;}};
      Object.defineProperty(window,'speechSynthesis',{configurable:true,value:{
        getVoices:()=>[{lang:'en-GB',name:'George'},{lang:'en-US',name:'Microsoft David'}],
        cancel:()=>{},
        speak:u=>{window.lastNarrator={lang:u.lang,name:u.voice?.name,rate:u.rate,pitch:u.pitch};setTimeout(()=>u.onend?.(),20);}
      }});
    }''')
    open_panel(page)
    page.locator('#metternich-test-voice').click()
    page.wait_for_function('window.lastNarrator!==null')
    assert page.evaluate('window.lastNarrator')==dict(lang='en-US',name='Microsoft David',rate=.94,pitch=1)
