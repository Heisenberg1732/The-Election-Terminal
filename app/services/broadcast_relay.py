"""Own the small broadcast process independently of election collectors.

The public application URLs remain compatible. New pages connect directly
to this process for broadcasting; old WebSocket URLs are bridged to it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import secrets
import subprocess
import sys
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]


class BroadcastRelay:
    def __init__(self, port=None, origin_port=None):
        self.port = port
        self.origin_port = origin_port
        self.process = None
        self.ready = False
        self.stopping = False
        self.instance = secrets.token_hex(16)
        self.token = secrets.token_hex(32)
        self._opener = build_opener(ProxyHandler({}))

    @property
    def enabled(self):
        # On a public website the separate relay process is off unless asked for (REMOTE_RELAY_ENABLED=1): it would listen on a second port on every
        # interface, and the main server already carries broadcasting on its own port there.
        from app.services import security

        default = '0' if security.public_mode() else '1'
        return os.environ.get('REMOTE_RELAY_CHILD') != '1' and os.environ.get('REMOTE_RELAY_ENABLED', default) != '0'

    @property
    def public_port(self):
        return self.port if self.ready and self.process and self.process.poll() is None else None

    def get_json(self, path, *, params=None, host=None, scheme=None, internal=False, method='GET', timeout=.5):
        if not self.process or self.process.poll() is not None:
            return None
        url = f'http://127.0.0.1:{self.port}{path}'
        if params:
            url += '?' + urlencode(params)
        headers = {'Host': host} if host else {}
        if scheme:
            headers['X-Relay-Proto'] = scheme
        if internal:
            headers['X-Relay-Token'] = self.token
        try:
            with self._opener.open(Request(url, headers=headers, method=method), timeout=timeout) as response:
                raw = response.read(65537)
                if len(raw) > 65536:
                    return None
                return json.loads(raw)
        except (OSError, ValueError):
            return None

    async def start(self):
        if not self.enabled:
            return
        try:
            self.port = self.port or int(os.environ.get('REMOTE_RELAY_PORT', '8001'))
            self.origin_port = self.origin_port or int(os.environ.get('REMOTE_RELAY_ORIGIN_PORT', '8000'))
            if not 1 <= self.port <= 65535 or not 1 <= self.origin_port <= 65535 or self.port == self.origin_port:
                raise ValueError('Invalid broadcast relay ports')
        except (ValueError, TypeError):
            log.error('Invalid broadcast relay port configuration; retaining compatible transport')
            return
        if self.process and self.process.poll() is None:
            return
        self.stopping = False
        self.ready = False
        env = {**os.environ, 'REMOTE_RELAY_CHILD': '1', 'REMOTE_RELAY_TOKEN': self.token,
               'REMOTE_RELAY_INSTANCE': self.instance, 'REMOTE_RELAY_PORT': str(self.port),
               'REMOTE_RELAY_ORIGIN_PORT': str(self.origin_port)}
        executable = sys.executable
        if os.name == 'nt':
            # A Windows venv launcher creates another Python process. Track
            # the actual worker so terminating it cannot leave a port orphan.
            executable = getattr(sys, '_base_executable', sys.executable)
            env['PYTHONPATH'] = os.pathsep.join(str(p) for p in sys.path if p)
        try:
            self.process = subprocess.Popen(
                [executable, '-u', '-B', '-m', 'app.remote_relay', '--parent', str(os.getpid())],
                cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except OSError:
            log.exception('Could not start isolated broadcast relay; retaining compatible transport')
            return
        # The child imports only the relay, never the election app or collectors.
        for _ in range(30):
            if self.process.poll() is not None:
                break
            status = await asyncio.to_thread(self.get_json, '/internal/relay-health', internal=True)
            if status and status.get('instance') == self.instance:
                self.ready = True
                log.info('Independent broadcast relay ready on port %s', self.port)
                return
            await asyncio.sleep(.1)
        log.warning('Broadcast relay unavailable; compatible main-server transport remains available')

    async def run_forever(self):
        retry = 1
        while not self.stopping:
            if not self.process or self.process.poll() is not None:
                await self.start()
                if not self.public_port:
                    await asyncio.sleep(retry)
                    retry = min(retry*2, 30)
                    continue
            elif not self.ready:
                status = await asyncio.to_thread(self.get_json, '/internal/relay-health', internal=True)
                self.ready = bool(status and status.get('instance') == self.instance)
            retry = 1
            await asyncio.sleep(1)

    async def stop(self):
        self.stopping = True
        self.ready = False
        if self.process and self.process.poll() is None:
            await asyncio.to_thread(self.get_json, '/internal/relay-stop', internal=True, method='POST')
        process, self.process = self.process, None
        if process and process.poll() is None:
            try:
                await asyncio.to_thread(process.wait, 2)
            except subprocess.TimeoutExpired:
                process.terminate()
                await asyncio.to_thread(process.wait, 3)

    def page_port(self, request):
        # Plain local HTTP is the direct transport. TLS deployments retain
        # the compatible same-origin bridge; a direct TLS relay needs a proxy.
        if request.url.scheme == 'http' and (request.url.port or 80) == self.origin_port:
            return self.public_port
        return None


relay = BroadcastRelay()


async def bridge_legacy_socket(ws, room, role, allow=None):
    """Compatibility only. Refreshed clients bypass this busy parent loop.

    `allow(size)` (optional) is the visitor's bandwidth budget (routes_remote.py): a frame it refuses is dropped here, before it reaches the relay."""
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed, WebSocketException
    from starlette.websockets import WebSocketDisconnect, WebSocketState

    port = relay.public_port
    query = urlencode(dict(ws.query_params))
    url = f'ws://127.0.0.1:{port}/ws/remote/{room}/{role}' + ('?' + query if query else '')
    accepted = False
    close_code = 1013
    try:
        # The shared token tells the relay this connection is the main server's own bridge (the visitor rules were applied to the real visitor here).
        async with connect(url, proxy=None, open_timeout=1, close_timeout=1, max_size=8*1024*1024, additional_headers={'X-Relay-Token': relay.token}) as backend:
            await ws.accept()
            accepted = True

            async def upstream():
                while True:
                    raw = await ws.receive_text()
                    if len(raw) > 8*1024*1024:
                        await ws.close(code=1009)
                        return
                    if allow is not None and not allow(len(raw)):
                        continue
                    await backend.send(raw)

            async def downstream():
                async for raw in backend:
                    if isinstance(raw, str):
                        await ws.send_text(raw)

            tasks = [asyncio.create_task(upstream()), asyncio.create_task(downstream())]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
                close_code = backend.close_code or 1013
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    except ConnectionClosed as error:
        close_code = error.rcvd.code if error.rcvd else 1013
    except (OSError, TimeoutError, WebSocketException, WebSocketDisconnect):
        pass
    finally:
        if ws.application_state != WebSocketState.DISCONNECTED:
            safe_code = close_code if close_code in (1000, 1001, 1008, 1009, 1011, 1012, 1013) else 1013
            await ws.close(code=safe_code if accepted else 1011)
