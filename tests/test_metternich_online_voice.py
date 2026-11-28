import asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from app.api import routes_metternich as routes
from app.services import metternich_online_voice as voice


@pytest.fixture(autouse=True)
def enable_archived_assistant(monkeypatch):
    monkeypatch.setenv("METTERNICH_ENABLED", "1")


@pytest.fixture(autouse=True)
def clean_cache(monkeypatch,tmp_path):
    voice._cached.cache_clear()
    monkeypatch.setattr(voice,'_failure_until',0)
    monkeypatch.setattr(voice,'PREPARED_DIR',tmp_path)
    routes._buckets.clear()
    yield
    voice._cached.cache_clear()
    routes._buckets.clear()


def test_cached_voice_is_american_and_failed_service_backs_off(monkeypatch):
    calls=[]
    async def generate(text):
        calls.append(text)
        if text=='fail': raise TimeoutError()
        return b'ID3speech'
    monkeypatch.setattr(voice,'enabled',lambda:True)
    monkeypatch.setattr(voice,'_generate',generate)
    assert voice.VOICE.startswith('en-US-')
    assert voice.synthesize('Yes, Boss?')==voice.synthesize('Yes, Boss?')==b'ID3speech'
    assert calls==['Yes, Boss?']
    with pytest.raises(TimeoutError): voice.synthesize('fail')
    with pytest.raises(RuntimeError): voice.synthesize('retry')
    assert voice.synthesize('Yes, Boss?')==b'ID3speech'  # prepared greetings survive an outage
    assert calls==['Yes, Boss?','fail']


def test_online_synthesis_preserves_punctuation_and_limits_audio(monkeypatch):
    edge_tts=pytest.importorskip('edge_tts')
    calls=[]
    class Request:
        def __init__(self,text,voice,**kwargs): calls.append((text,voice,kwargs))
        async def stream(self):
            yield {'type':'WordBoundary'}
            yield {'type':'audio','data':b'ID3audio'}
    monkeypatch.setattr(edge_tts,'Communicate',Request)
    assert asyncio.run(voice._generate("Yes, Boss? I'm Metternich."))==b'ID3audio'
    assert calls[0][0]=="Yes, Boss? I'm Metternick."
    assert calls[0][1]=='en-US-GuyNeural'
    assert calls[0][2]['rate']=='-8%' and calls[0][2]['pitch']=='+0Hz'


def test_local_only_setting_disables_network(monkeypatch):
    monkeypatch.setenv('METTERNICH_VOICE','local')
    assert not voice.enabled()


def test_voice_and_pacing_changes_cannot_reuse_prepared_old_audio(monkeypatch):
    original=voice._prepared_path('Yes, Boss?')
    original.parent.mkdir(parents=True,exist_ok=True)
    original.write_bytes(b'ID3old-settings')
    monkeypatch.setattr(voice,'RATE','-12%')
    assert voice._prepared_path('Yes, Boss?')!=original
    assert voice._prepared('Yes, Boss?') is None
    assert voice._prepared_path('A private answer about my account.') is None


def test_capabilities_describe_current_voice_and_locale(monkeypatch):
    app=FastAPI();app.include_router(routes.router)
    monkeypatch.setattr(voice,'enabled',lambda:True)
    with TestClient(app) as client:
        data=client.get('/api/metternich/capabilities').json()
    assert data['voice_locale']=='en-US'
    assert 'Guy' in data['voice'] and 'American' in data['voice']


def test_endpoint_uses_mp3_and_local_wav_on_online_failure(monkeypatch):
    app=FastAPI()
    app.include_router(routes.router)
    monkeypatch.setattr(voice,'enabled',lambda:True)
    monkeypatch.setattr(voice,'synthesize',lambda text:b'ID3speech')
    monkeypatch.setattr(routes.metternich_speech,'synthesize',lambda text:b'RIFFlocal')
    with TestClient(app) as client:
        response=client.post('/api/metternich/speech',json={'text':'Yes, Boss?'})
        assert response.status_code==200 and response.headers['content-type']=='audio/mpeg'
        assert response.headers['x-metternich-voice']=='edge-guy'
        def fail(text): raise TimeoutError()
        monkeypatch.setattr(voice,'synthesize',fail)
        response=client.post('/api/metternich/speech',json={'text':'Yes, Boss?'})
        assert response.status_code==200 and response.content==b'RIFFlocal'
        assert response.headers['content-type']=='audio/wav'


def test_prepared_greeting_does_not_wait_behind_long_speech(monkeypatch):
    app=FastAPI()
    app.include_router(routes.router)
    monkeypatch.setattr(voice,'enabled',lambda:True)
    monkeypatch.setattr(voice,'_prepared',lambda text:b'ID3greeting')
    monkeypatch.setattr(routes,'_speech_slots',asyncio.Semaphore(0))
    with TestClient(app) as client:
        response=client.post('/api/metternich/speech',json={'text':'Yes, Boss?'})
        assert response.status_code==200 and response.content==b'ID3greeting'
