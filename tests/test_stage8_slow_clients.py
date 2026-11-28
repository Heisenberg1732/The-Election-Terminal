"""Stage 8 of CODEBASE_AUDIT.md: one client that has stopped reading must not delay healthy clients or the live-results poller beyond a fixed send deadline,
and it must not hold memory (A12/A32). Fake sockets, short deadline."""
import asyncio
import json
import time

import pytest

from app.api import live_send  # noqa: F401  (the shared deadline helper)
from app.api import routes_live, routes_remote


class Healthy:
    def __init__(self):
        self.sent = []
        self.at = []

    async def accept(self):
        pass

    async def send_text(self, text):
        self.sent.append(text)
        self.at.append(time.monotonic())


class NotReading(Healthy):
    async def send_text(self, text):
        await asyncio.sleep(3600)                  # a peer whose receive buffer is full: the send never completes


@pytest.fixture(autouse=True)
def short_deadline(monkeypatch):
    monkeypatch.setattr(live_send, "SEND_DEADLINE_SECONDS", 0.3)


async def test_relay_is_not_held_up_by_a_peer_that_stopped_reading():
    manager = routes_remote.RoomManager()
    control, slow, healthy_a, healthy_b = Healthy(), NotReading(), Healthy(), Healthy()
    for role, ws in (("control", control), ("display", slow), ("display", healthy_a), ("display", healthy_b)):
        await manager.join("room1", role, ws)
    message = {"type": "navigate", "path": "/x"}
    started = time.monotonic()
    await manager.relay("room1", control, message)
    elapsed = time.monotonic() - started
    assert healthy_a.sent == [json.dumps(message)] and healthy_b.sent == [json.dumps(message)]
    assert max(healthy_a.at[0], healthy_b.at[0]) - started < 0.1                       # delivered at once, not after the slow peer's deadline
    assert elapsed < 0.3 + 0.5                                                          # the whole call is bounded by the deadline, not by the stuck peer
    assert slow not in manager.rooms["room1"]                                           # and the stuck peer is dropped so nothing queues behind it


async def test_the_message_is_serialized_once_not_per_recipient(monkeypatch):
    manager = routes_remote.RoomManager()
    control = Healthy()
    displays = [Healthy() for _ in range(5)]
    await manager.join("room1", "control", control)
    for d in displays:
        await manager.join("room1", "display", d)
    calls = []
    real = json.dumps
    monkeypatch.setattr(live_send.json, "dumps", lambda *a, **k: calls.append(1) or real(*a, **k))
    await manager.relay("room1", control, {"type": "navigate", "path": "/x"})
    assert len(calls) == 1                                                              # was one dumps per recipient (about 2.4 MB each for a map snapshot)
    assert all(d.sent == [real({"type": "navigate", "path": "/x"})] for d in displays)


async def test_the_live_results_broadcast_is_not_held_up_either():
    manager = routes_live.ConnectionManager()
    slow, healthy = NotReading(), Healthy()
    manager.active = [slow, healthy]
    started = time.monotonic()
    await manager.broadcast({"type": "race_update", "race_id": 1})
    assert time.monotonic() - started < 0.3 + 0.5
    assert len(healthy.sent) == 1 and manager.active == [healthy]


async def test_a_failing_peer_is_still_removed_and_others_still_receive():
    class Broken(Healthy):
        async def send_text(self, text):
            raise RuntimeError("connection reset")

    manager = routes_remote.RoomManager()
    control, broken, healthy = Healthy(), Broken(), Healthy()
    for role, ws in (("control", control), ("display", broken), ("display", healthy)):
        await manager.join("room1", role, ws)
    await manager.relay("room1", control, {"type": "navigate", "path": "/x"})
    assert broken not in manager.rooms["room1"] and len(healthy.sent) == 1
