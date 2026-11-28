"""The retained assistant is unavailable by default, not merely hidden."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.api import routes_metternich


@pytest.fixture(autouse=True)
def disabled(monkeypatch):
    monkeypatch.delenv('METTERNICH_ENABLED', raising=False)


@pytest.mark.parametrize('url', ['/', '/faq', '/polls'])
def test_no_assistant_ui_or_scripts(url):
    response = TestClient(app).get(url)
    assert response.status_code == 200
    for fragment in ['id="metternich-btn"', 'id="metternich-panel"', '/js/metternich.js',
                     '/js/metternich_navigation.js', '/css/metternich.css', 'id="faq-assistant"']:
        assert fragment not in response.text
    assert 'id="settings-btn"' in response.text


@pytest.mark.parametrize('method,path,body', [
    ('GET', 'capabilities', None), ('GET', 'account', None),
    ('POST', 'command', {'text': 'Show Texas Senate results'}),
    ('POST', 'speech', {'text': 'Yes, Boss?'}),
    ('POST', 'account', {'api_key': 'x'*40}), ('DELETE', 'account', None),
])
def test_every_assistant_endpoint_is_disabled(method, path, body, monkeypatch):
    monkeypatch.setenv('METTERNICH_PUBLIC_CHAT', '1')
    monkeypatch.setenv('METTERNICH_PUBLIC_SPEECH', '1')

    def unexpected(*args, **kwargs):
        raise AssertionError('A disabled assistant must not process a request')

    monkeypatch.setattr(routes_metternich.metternich, 'resolve', unexpected)
    monkeypatch.setattr(routes_metternich.metternich_account, 'status', unexpected)
    monkeypatch.setattr(routes_metternich.metternich_chat, 'answer', unexpected)
    response = TestClient(app).request(method, '/api/metternich/'+path, json=body)
    assert response.status_code == 404


def test_explicit_opt_in_retains_the_archived_ui_and_command_handler(monkeypatch):
    monkeypatch.setenv('METTERNICH_ENABLED', '1')
    monkeypatch.setattr(routes_metternich.metternich_chat, 'is_question', lambda *args: False)
    monkeypatch.setattr(routes_metternich.metternich, 'resolve', lambda *args, **kwargs: {'text': 'test reply'})
    client = TestClient(app)
    assert 'id="metternich-btn"' in client.get('/').text
    response = client.post('/api/metternich/command', json={'text': 'Show Texas'}, headers={'origin': 'http://testserver'})
    assert response.status_code == 200 and response.json()['text'] == 'test reply'
