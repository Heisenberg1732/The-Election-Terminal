import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api import routes_remote
from app.services import remote_guard as guard

TARGET = {'root':'county-panel','id':'race-summary','path':[0,1]}
POINTER = {'type':'pointer-sync','visible':True,'page':'/state/26','target':TARGET,'x':.25,'y':.75}
SCROLL = {'type':'scroll-sync','page':'/state/26','positions':[{'target':TARGET,'x':0,'y':.7}]}


def test_pointer_both_directions_but_only_controller_scrolls():
    assert guard.validate_display_message(POINTER)
    assert guard.validate_control_message(POINTER)
    assert guard.validate_control_message(SCROLL)
    assert not guard.validate_display_message(SCROLL)
    assert guard.validate_control_message({'type':'pointer-sync','visible':False})


@pytest.mark.parametrize('target', [None, {'root':'evil','id':'','path':[]},
    {'root':'page','id':'x[onclick]','path':[]}, {'root':'map','id':'','path':[True]},
    {'root':'map','id':'','path':[-1]}, {'root':'map','id':'','path':[0]*33}])
def test_bad_interaction_targets_are_rejected(target):
    assert not guard.validate_control_message({**POINTER,'target':target})
    assert not guard.validate_control_message({**SCROLL,'positions':[{'target':target,'x':0,'y':.5}]})


@pytest.mark.parametrize('value', [True, -1, 1.1, float('nan'), float('inf'), '0.5'])
def test_bad_positions_are_rejected(value):
    assert not guard.validate_display_message({**POINTER,'x':value})
    assert not guard.validate_control_message({**SCROLL,'positions':[{'target':TARGET,'x':0,'y':value}]})


def test_interaction_messages_have_no_navigation_or_unbounded_payloads():
    assert not guard.validate_control_message({**POINTER,'page':'https://example.test'})
    assert not guard.validate_control_message({**POINTER,'onclick':'evil()'})
    assert not guard.validate_control_message({**SCROLL,'positions':SCROLL['positions']*33})


def test_real_relay_keeps_pointer_bidirectional_scroll_one_way():
    app=FastAPI()
    app.include_router(routes_remote.router)
    routes_remote.manager.rooms.clear()
    try:
        with TestClient(app) as client:
            with client.websocket_connect('/ws/remote/interactions/display') as display, client.websocket_connect('/ws/remote/interactions/control') as control:
                control.send_json(POINTER)
                assert display.receive_json()==POINTER
                display.send_json(POINTER)
                assert control.receive_json()==POINTER
                control.send_json(SCROLL)
                assert display.receive_json()==SCROLL
                display.send_json(SCROLL)
                display.send_json({'type':'ping'})
                assert display.receive_json()=={'type':'pong'}
                control.send_json({'type':'ping'})
                assert control.receive_json()=={'type':'pong'}
    finally:
        routes_remote.manager.rooms.clear()
