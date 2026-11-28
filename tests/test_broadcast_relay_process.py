"""Real isolated relay, legacy URLs, origin restrictions and parent-loop stalls."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import threading
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest
from websockets.asyncio.client import connect

from app.api import routes_remote
from app.services import broadcast_relay, remote_guard
from app.services.broadcast_relay import BroadcastRelay


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


@pytest.fixture
async def worker(monkeypatch):
    monkeypatch.setenv('REMOTE_RELAY_ENABLED', '1')
    relay = BroadcastRelay(port=free_port(), origin_port=free_port())
    await relay.start()
    assert relay.public_port is not None, 'isolated relay did not become ready'
    try:
        yield relay
    finally:
        process = relay.process
        await relay.stop()
        assert process.poll() is not None


@pytest.mark.parametrize('origin,host,allowed', [
    ('http://127.0.0.1:8000', '127.0.0.1:8001', True),
    ('http://100.95.240.12:8000', '100.95.240.12:8001', True),
    ('http://[::1]:8000', '[::1]:8001', True),
    ('http://foreign.test:8000', '127.0.0.1:8001', False),
    ('http://127.0.0.1:9000', '127.0.0.1:8001', False),
    ('http://127.0.0.1:8000', '127.0.0.1:9001', False),
])
def test_only_the_expected_page_origin_can_use_the_direct_relay(monkeypatch, origin, host, allowed):
    monkeypatch.setenv('REMOTE_RELAY_CHILD', '1')
    monkeypatch.setenv('REMOTE_RELAY_PORT', '8001')
    monkeypatch.setenv('REMOTE_RELAY_ORIGIN_PORT', '8000')
    assert remote_guard.origin_allowed(origin, host) is allowed
    monkeypatch.delenv('REMOTE_RELAY_CHILD')
    assert not remote_guard.origin_allowed(origin, host)


async def test_private_health_requires_token_and_stop_releases_port(worker):
    async with httpx.AsyncClient(trust_env=False) as client:
        response = await client.get(f'http://127.0.0.1:{worker.port}/internal/relay-health')
        assert response.status_code == 404
    assert worker.get_json('/internal/relay-health', internal=True)['instance'] == worker.instance
    assert worker.page_port(type('Request', (), {'url': httpx.URL(f'http://localhost:{worker.origin_port}/')})()) == worker.port
    assert worker.page_port(type('Request', (), {'url': httpx.URL(f'https://localhost:{worker.origin_port}/')})()) is None
    info=worker.get_json('/api/remote/join-info',params={'room':'TLS'},host='display.test:8000',
                         scheme='https',internal=True,timeout=3)
    assert info['url']=='https://display.test:8000/?remote=TLS'


async def test_legacy_urls_and_public_room_discovery_share_the_same_rooms(worker, monkeypatch):
    monkeypatch.setattr(routes_remote, 'broadcast_relay', worker)
    monkeypatch.setattr(broadcast_relay, 'relay', worker)
    app = FastAPI()
    app.include_router(routes_remote.router)
    message = {'type': 'navigate', 'path': '/state/26'}
    with TestClient(app) as client:
        with client.websocket_connect('/ws/remote/BRIDGE/display') as display, \
             client.websocket_connect('/ws/remote/BRIDGE/control') as control:
            control.send_json(message)
            assert display.receive_json() == message
            assert client.get('/api/remote/rooms').json() == {'rooms': ['BRIDGE']}
            # A display still cannot steer the controller through the bridge.
            display.send_json(message)
            control.send_json({'type': 'ping'})
            assert control.receive_json() == {'type': 'pong'}
    assert worker.get_json('/api/remote/rooms') == {'rooms': []}


async def test_input_stays_under_one_second_while_parent_loop_is_blocked(worker):
    ready = threading.Event()

    def measure():
        async def run():
            url = f'ws://127.0.0.1:{worker.port}/ws/remote/STRESS/'
            origin = f'http://127.0.0.1:{worker.origin_port}'
            async with connect(url+'display?peer=D&channel=input', origin=origin, proxy=None) as display, \
                 connect(url+'control?peer=C&channel=input', origin=origin, proxy=None) as control:
                ready.set()
                measured = []
                for i in range(60):
                    message = {'type': 'hover-sync', 'source': 'C', 'seq': i, 'visible': True,
                               'page': '/', 'recipe': '', 'target': {'root': 'map', 'id': '', 'path': []},
                               'x': .5, 'y': .5, 'html': f'<strong>Input {i}</strong>'}
                    started = time.perf_counter()
                    await control.send(json.dumps(message))
                    assert json.loads(await asyncio.wait_for(display.recv(), 1)) == message
                    measured.append((time.perf_counter()-started)*1000)
                    await asyncio.sleep(.04)
                return measured
        return asyncio.run(run())

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(measure)
        assert await asyncio.to_thread(ready.wait, 5)
        # Deliberately stall the parent event loop. The real collector loop is
        # allowed to be busy; it no longer owns broadcast sockets or timers.
        time.sleep(2)
        measured = await asyncio.wrap_future(future)
    assert len(measured) == 60 and max(measured) < 1000
    out = Path('output/audits/broadcast_consistency_2026-11-12')
    out.mkdir(parents=True, exist_ok=True)
    (out/'blocked-parent-input.json').write_text(json.dumps({'parent_stall_ms': 2000, 'input_ms': measured,
                                                           'max_ms': max(measured)}, indent=2))


async def test_occupied_port_is_not_mistaken_for_our_relay(monkeypatch):
    monkeypatch.setenv('REMOTE_RELAY_ENABLED', '1')
    with socket.socket() as occupied:
        occupied.bind(('127.0.0.1', 0))
        occupied.listen()
        worker = BroadcastRelay(port=occupied.getsockname()[1], origin_port=free_port())
        try:
            await worker.start()
            assert worker.public_port is None
            assert occupied.fileno() >= 0
        finally:
            await worker.stop()


async def test_crashed_worker_is_restarted_by_its_supervisor(worker):
    monitor=asyncio.create_task(worker.run_forever())
    previous=worker.process
    try:
        previous.terminate()
        await asyncio.to_thread(previous.wait,3)
        for _ in range(100):
            if worker.public_port and worker.process.pid!=previous.pid:break
            await asyncio.sleep(.1)
        else:pytest.fail('worker was not restarted')
        assert worker.get_json('/internal/relay-health',internal=True)['ready']
    finally:
        monitor.cancel()
        await asyncio.gather(monitor,return_exceptions=True)


def test_parent_handle_reports_a_live_parent():
    from app.remote_relay import parent_handle
    alive, close = parent_handle(os.getpid() if os.name == 'nt' else os.getppid())
    try:
        assert alive()
    finally:
        close()


@pytest.mark.parametrize('port', ['not-a-port', '0', '70000', '8000'])
async def test_invalid_configuration_cannot_take_down_the_application(monkeypatch, port):
    monkeypatch.setenv('REMOTE_RELAY_ENABLED','1')
    monkeypatch.setenv('REMOTE_RELAY_PORT',port)
    relay=BroadcastRelay()
    await relay.start()
    assert relay.public_port is None and relay.process is None
    await relay.stop()
