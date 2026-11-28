"""Sending one message to many WebSockets without letting a slow one hold up the rest (CODEBASE_AUDIT.md A12/A32).

The relay and the live-results broadcast used to send to each recipient in turn, so one connection that had stopped reading stalled every other recipient (and the
live-results poller that awaits the broadcast) for as long as its send took. Now every recipient is sent to concurrently, each with the same deadline; a socket that
misses it, or fails, is reported back so the caller drops it. Nothing is queued, so memory stays bounded by the number of connections, and the message is serialized
once for all recipients rather than once per recipient (a map snapshot is about 2.4 MB).
"""
from __future__ import annotations

import asyncio
import json

SEND_DEADLINE_SECONDS = 5.0


async def send_to_all(sockets, message: dict, *, timeout: float | None = None) -> list:
    """Send concurrently with the default or supplied deadline; return failed sockets for the caller to drop."""
    payload = json.dumps(message)
    deadline = SEND_DEADLINE_SECONDS if timeout is None else timeout

    async def one(ws):
        try:
            await asyncio.wait_for(ws.send_text(payload), timeout=deadline)
            return None
        except Exception:                          # includes asyncio.TimeoutError: a peer that is not reading
            return ws

    results = await asyncio.gather(*(one(ws) for ws in sockets))
    return [ws for ws in results if ws is not None]
