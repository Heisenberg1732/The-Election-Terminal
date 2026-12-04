"""Bounded hover payloads and independent low-latency broadcast transport."""
import asyncio
import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api import routes_remote
from app.services import remote_guard as guard
from tests.test_stage8_slow_clients import Healthy, NotReading

HOVER = {'type': 'hover-sync', 'source': 'TABLET', 'seq': 1, 'visible': True,
         'page': '/?office=SENATE', 'recipe': '',
         'target': {'root': 'map', 'id': '', 'path': []}, 'x': .4, 'y': .6,
         'html': '<strong>County results</strong><div>Recorded votes</div>'}


@pytest.mark.parametrize('changes', [
    {'source': ''}, {'source': '../x'}, {'seq': True}, {'seq': -1}, {'seq': 2**53},
    {'html': ''}, {'html': 'x' * (guard.MAX_HOVER_HTML + 1)}, {'html': None},
    {'page': '//foreign.test'}, {'recipe': 'javascript:alert(1)'}, {'x': float('nan')},
    {'target': {'root': 'map', 'id': '', 'path': [-1]}}, {'extra': 'unbounded'},
])
def test_invalid_hover_is_rejected(changes):
    assert not guard.validate_control_message({**HOVER, **changes})


def test_hover_is_passive_and_controller_only():
    assert guard.validate_control_message(HOVER)
    assert not guard.validate_display_message(HOVER)
    hidden = {key: HOVER[key] for key in ('type', 'source', 'seq')}
    assert guard.validate_control_message({**hidden, 'visible': False})
    assert not guard.validate_control_message({**hidden, 'visible': False, 'html': 'extra'})
    assert guard.validate_display_message({'type': 'request-hover'})
    assert not guard.validate_display_message({'type': 'request-hover', 'html': 'extra'})


@pytest.mark.parametrize('attribute,value,valid', [
    ('class', 'zoom-control hidden', True), ('class', 'x" onclick="evil()', False),
    ('display', 'none', True), ('display', 'url(https://foreign.test)', False),
    ('viewBox', '0 0 1024 768', True), ('viewBox', '0 0 1 1 2', False),
    ('width', '1024', True), ('width', 'expression(evil())', False),
    # the 3D Population Map's viewpoint: five numbers and nothing else
    ('data-camera', '-1.5774,1.2858,1,0,60', True), ('data-camera', '1,2,3', False), ('data-camera', '1,2,3,4,url(x)', False),
])
def test_small_layout_attributes_remain_bounded(attribute, value, valid):
    assert guard.valid_map_attribute(attribute, value) is valid


async def test_input_bypasses_a_blocked_map_send_without_duplicate_delivery():
    manager = routes_remote.RoomManager()
    control, view, fast, legacy = Healthy(), NotReading(), Healthy(), Healthy()
    await manager.join('room', 'control', control, channel='input', peer_id='TABLET')
    await manager.join('room', 'display', view, peer_id='LAPTOP')
    await manager.join('room', 'display', fast, channel='input', peer_id='LAPTOP')
    await manager.join('room', 'display', legacy)
    # A view send is deliberately unable to finish; this is independent of
    # network speed and proves the fast lane is not queued behind the map.
    slow_send = asyncio.create_task(manager.relay('room', control, {'type': 'dom-sync'}))
    await asyncio.sleep(.01)
    started = time.monotonic()
    await manager.relay_input('room', control, HOVER)
    assert time.monotonic() - started < .1
    assert not slow_send.done()
    assert fast.sent == [json.dumps(HOVER)]
    assert legacy.sent[-1] == json.dumps(HOVER)
    assert view.sent == []
    assert manager.display_room_codes() == ['room']
    slow_send.cancel()
    with pytest.raises(asyncio.CancelledError):
        await slow_send
    manager.leave('room', fast)
    assert fast not in manager.peer_ids and fast not in manager.input_rooms['room']


async def test_stuck_input_peer_is_closed_and_healthy_peer_is_immediate():
    class Stuck(NotReading):
        closed = None

        async def close(self, code):
            self.closed = code

    manager = routes_remote.RoomManager()
    control, stuck, healthy = Healthy(), Stuck(), Healthy()
    for role, ws, peer in [('control', control, 'T'), ('display', stuck, 'L'), ('display', healthy, 'M')]:
        await manager.join('room', role, ws, channel='input', peer_id=peer)
    started = time.monotonic()
    await manager.relay_input('room', control, HOVER)
    assert healthy.at[0] - started < .1
    assert time.monotonic() - started < .7
    assert stuck.closed == 1013
    assert stuck not in manager.input_rooms['room'] and stuck not in manager.peer_ids


def test_real_input_sockets_restrict_roles_and_large_view_messages(monkeypatch):
    app = FastAPI()
    app.include_router(routes_remote.router)
    manager = routes_remote.RoomManager()
    monkeypatch.setattr(routes_remote, 'manager', manager)
    with TestClient(app) as client:
        with client.websocket_connect('/ws/remote/room/display?peer=LAPTOP') as view, \
             client.websocket_connect('/ws/remote/room/display?peer=LAPTOP&channel=input') as display, \
             client.websocket_connect('/ws/remote/room/control?peer=TABLET&channel=input') as control:
            control.send_json(HOVER)
            assert display.receive_json() == HOVER
            view.send_json({'type': 'ping'})
            assert view.receive_json() == {'type': 'pong'}  # no duplicated hover
            for invalid in ({'type': 'navigate', 'path': '/state/26'},
                            {'type': 'dom-sync', 'regions': {}}, {**HOVER, 'source': 'SPOOF'}):
                control.send_json(invalid)
            display.send_json(HOVER)  # a display cannot inject tooltip content
            control.send_json({'type': 'ping'})
            assert control.receive_json() == {'type': 'pong'}
            display.send_json({'type': 'request-hover'})
            assert control.receive_json() == {'type': 'request-hover'}
        assert not manager.rooms and not manager.input_rooms and not manager.peer_ids


@pytest.mark.parametrize('url,headers', [
    ('/ws/remote/room/control?channel=input', {}),
    ('/ws/remote/room/control?peer=T&channel=unknown', {}),
    ('/ws/remote/room/control?peer=T&channel=input', {'origin': 'https://foreign.test'}),
])
def test_bad_input_handshakes_are_refused(url, headers):
    app = FastAPI()
    app.include_router(routes_remote.router)
    with TestClient(app) as client, pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(url, headers=headers):
            pass
