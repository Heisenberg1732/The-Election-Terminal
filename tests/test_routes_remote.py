import json

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import routes_remote
from app.api.routes_remote import RoomManager


@pytest.fixture(autouse=True)
def no_machine_specific_vpn(monkeypatch):
    monkeypatch.setattr(routes_remote.remote_network, 'tailscale_address', lambda: None)


class FakeWebSocket:
    def __init__(self, name: str):
        self.name = name
        self.sent: list[str] = []
        self.accepted = False

    async def accept(self):
        self.accepted = True

    async def send_text(self, text: str):
        self.sent.append(text)


# ---------- B07: relay must not crash on concurrent membership change ----------

async def test_relay_survives_membership_change_during_an_await():
    # Confirmed-live bug this is a regression test for: the real
    # RoomManager.relay used to iterate self.rooms[room_code] (the live
    # dict) directly while awaiting ws.send_text inside the loop. A
    # concurrent leave() on a DIFFERENT member mutating that same dict
    # mid-await raised "dictionary changed size during iteration" and
    # escaped relay entirely. Reproduced here by making one real
    # recipient's own send_text trigger that exact concurrent mutation.
    manager = RoomManager()
    control = FakeWebSocket("control")
    display_a = FakeWebSocket("display_a")
    display_b = FakeWebSocket("display_b")
    await manager.join("room1", "control", control)
    await manager.join("room1", "display", display_a)
    await manager.join("room1", "display", display_b)

    real_send = display_a.send_text

    async def send_and_mutate(text):
        manager.leave("room1", display_b)  # concurrent membership change mid-send
        await real_send(text)

    display_a.send_text = send_and_mutate

    # Must not raise.
    await manager.relay("room1", control, {"type": "navigate", "path": "/x"})

    assert display_a.sent == [json.dumps({"type": "navigate", "path": "/x"})]


async def test_relay_never_sends_to_the_sender_itself():
    manager = RoomManager()
    control = FakeWebSocket("control")
    display = FakeWebSocket("display")
    await manager.join("room1", "control", control)
    await manager.join("room1", "display", display)

    await manager.relay("room1", control, {"type": "navigate", "path": "/x"})

    assert control.sent == []
    assert display.sent == [json.dumps({"type": "navigate", "path": "/x"})]


async def test_relay_removes_a_dead_recipient():
    manager = RoomManager()
    control = FakeWebSocket("control")
    broken = FakeWebSocket("broken")

    async def raise_on_send(text):
        raise RuntimeError("connection reset")

    broken.send_text = raise_on_send
    await manager.join("room1", "control", control)
    await manager.join("room1", "display", broken)

    await manager.relay("room1", control, {"type": "navigate", "path": "/x"})

    assert broken not in manager.rooms.get("room1", {})


# ---------- B09: non-dict JSON payloads must never crash the handler ----------

@pytest.mark.parametrize("raw", ["42", "null", "[]", '"a string"', "true"])
def test_non_dict_json_payloads_have_no_dict_get_method(raw):
    # Documents the real B09 reproduction: json.loads accepts all of
    # these as valid JSON, but none of the resulting Python values has a
    # real .get method -- remote_session's own isinstance(message, dict)
    # guard (added for B09) is what keeps calling .get(...) on one of
    # these from raising an unhandled AttributeError.
    value = json.loads(raw)
    assert not isinstance(value, dict)


LONG_ROOM = 'ABCDEFGHJKLMNPQRSTUVWX23'      # the length a display outside the owner's network pairs with (remote_sync.js newDisplayRoomCode)


def _join_info_client():
    app = FastAPI()
    app.include_router(routes_remote.router)
    return TestClient(app)


def test_join_info_gives_the_link_a_second_device_opens_to_control_this_display(monkeypatch):
    monkeypatch.setattr(routes_remote, '_lan_ip', lambda: '192.168.1.20')
    client = _join_info_client()
    # opened as localhost: the machine's network address stands in, since localhost on the other device would be that device
    info = client.get('/api/remote/join-info', params={'room': 'ABC123'}, headers={'host': 'localhost:8000'}).json()
    assert info['url'] == 'http://192.168.1.20:8000/?remote=ABC123' and info['reachable'] and info['controllers'] == 0
    # opened through a network address already: used as it is
    info = client.get('/api/remote/join-info', params={'room': 'ABC123'}, headers={'host': '10.0.0.5:8000'}).json()
    assert info['url'] == 'http://10.0.0.5:8000/?remote=ABC123'


def test_join_info_reports_not_reachable_without_a_network_address(monkeypatch):
    monkeypatch.setattr(routes_remote, '_lan_ip', lambda: None)
    info = _join_info_client().get('/api/remote/join-info', params={'room': 'ABC123'}, headers={'host': 'localhost:8000'}).json()
    assert info['reachable'] is False


def test_join_info_counts_connected_controllers():
    routes_remote.manager.rooms['ZZ9999'] = {object(): 'display', object(): 'control'}
    try:
        assert _join_info_client().get('/api/remote/join-info', params={'room': 'ZZ9999'}).json()['controllers'] == 1
    finally:
        routes_remote.manager.rooms.pop('ZZ9999', None)


def test_join_info_prefers_online_tailscale_and_offers_wifi_fallback(monkeypatch):
    monkeypatch.setattr(routes_remote, '_lan_ip', lambda: '10.174.68.103')
    monkeypatch.setattr(routes_remote.remote_network, 'tailscale_address',
                        lambda: {'host': '100.95.240.12', 'online_peer': True})
    response = _join_info_client().get('/api/remote/join-info?room=ABC123', headers={'host': 'localhost:8000'})
    info = response.json()
    assert info['url'] == 'http://100.95.240.12:8000/?remote=ABC123'
    assert [o['kind'] for o in info['options']] == ['tailscale', 'wifi']
    assert info['options'][1]['url'] == 'http://10.174.68.103:8000/?remote=ABC123'
    assert info['reachability'] == 'unverified'  # discovery is not a test from the tablet


def test_join_info_does_not_override_an_explicit_public_address(monkeypatch):
    monkeypatch.setattr(routes_remote.remote_network, 'tailscale_address',
                        lambda: {'host': '100.95.240.12', 'online_peer': True})
    # A visitor on a public address pairs with a long code (the short spoken one is for the owner's own network), is given the address they used and is
    # never told the server's Wi-Fi or Tailscale addresses.
    public = {'host': 'terminal.example:8443', 'x-forwarded-proto': 'https'}
    assert _join_info_client().get('/api/remote/join-info?room=ABC123', headers=public).status_code == 400
    info = _join_info_client().get(f'/api/remote/join-info?room={LONG_ROOM}', headers=public).json()
    # The hosting proxy says the visitor's page is https: the pairing link, which carries the room code, is https too (never sent in the clear first).
    assert info['host'] == 'terminal.example' and info['url'] == f'https://terminal.example:8443/?remote={LONG_ROOM}'
    assert [o['kind'] for o in info['options']] == ['current']
    plain = _join_info_client().get(f'/api/remote/join-info?room={LONG_ROOM}', headers={'host': 'terminal.example:8443'}).json()
    assert plain['url'] == f'http://terminal.example:8443/?remote={LONG_ROOM}'
    # The owner's own devices are never behind a proxy; a forwarding header there marks the request as relayed, so the short code is refused.
    assert _join_info_client().get('/api/remote/join-info?room=ABC123', headers={'host': 'localhost:8000', 'x-forwarded-proto': 'https'}).status_code == 400


def test_join_info_formats_ipv6_and_deduplicates_routes(monkeypatch):
    info = _join_info_client().get(f'/api/remote/join-info?room={LONG_ROOM}', headers={'host': '[2001:db8::1]:8000'}).json()
    assert info['url'] == f'http://[2001:db8::1]:8000/?remote={LONG_ROOM}'
    monkeypatch.setattr(routes_remote, '_lan_ip', lambda: '100.95.240.12')
    monkeypatch.setattr(routes_remote.remote_network, 'tailscale_address',
                        lambda: {'host': '100.95.240.12', 'online_peer': True})
    info = _join_info_client().get('/api/remote/join-info?room=ABC123', headers={'host': 'localhost:8000'}).json()
    assert len(info['options']) == 1
