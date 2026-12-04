"""Small, supervised broadcast server. No database or collector imports."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
import hmac
import os

from fastapi import FastAPI, HTTPException, Request
import uvicorn

from app.api.routes_remote import router
from app.services import security


def parent_handle(pid):
    """Return (alive, close); Windows signal zero must never be used here."""
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE only
        return (lambda: bool(handle) and kernel.WaitForSingleObject(handle, 0) == 258,
                lambda: kernel.CloseHandle(handle) if handle else None)
    return lambda: os.getppid() == pid, lambda: None


def create_app(parent=0, shutdown=None):
    @asynccontextmanager
    async def lifespan(app):
        alive, close = parent_handle(parent) if parent else (lambda: True, lambda: None)

        async def watch():
            while alive():
                await asyncio.sleep(.5)
            if shutdown:
                shutdown()

        task = asyncio.create_task(watch()) if parent else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    # The relay listens on its own port, so it carries the same protections as the main server: response headers, and limits for anyone who is not on
    # the owner's own network (SECURITY_AUDIT.md). The module is standard-library only -- still no database or collector imports here.
    app.add_middleware(security.SecurityMiddleware)
    app.include_router(router)

    @app.get('/internal/relay-health')
    def health(request: Request):
        token = os.environ.get('REMOTE_RELAY_TOKEN', '')
        supplied = request.headers.get('X-Relay-Token', '')
        if not token or not hmac.compare_digest(supplied.encode('utf-8', 'ignore'), token.encode('utf-8')):
            raise HTTPException(404)
        return {'instance': os.environ.get('REMOTE_RELAY_INSTANCE'), 'ready': True}

    @app.post('/internal/relay-stop')
    def stop(request: Request):
        health(request)
        if shutdown:
            shutdown()
        return {'stopping': True}

    return app


if __name__ == '__main__':
    args = argparse.ArgumentParser()
    args.add_argument('--parent', type=int, default=0)
    parsed = args.parse_args()
    config = uvicorn.Config(create_app(parsed.parent, lambda: setattr(server, 'should_exit', True)),
                            host='0.0.0.0', port=int(os.environ.get('REMOTE_RELAY_PORT', '8001')),
                            log_level='warning', proxy_headers=False, ws_max_size=8*1024*1024,
                            # The controller and the display are on this network: squeezing every 1 MB map snapshot cost more than sending it.
                            ws_per_message_deflate=False,
                            timeout_graceful_shutdown=2)
    server = uvicorn.Server(config)
    server.run()
