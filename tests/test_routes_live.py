import json

from app.api.routes_live import ConnectionManager


class FakeWebSocket:
    def __init__(self, name: str):
        self.name = name
        self.sent: list[str] = []

    async def accept(self):
        pass

    async def send_text(self, text: str):
        self.sent.append(text)


async def test_broadcast_still_reaches_b_and_c_when_a_disconnects_during_send():
    # Confirmed-live bug this is a regression test for (code-bug review,
    # 2026-10-05, B08): the real ConnectionManager.broadcast used to
    # iterate self.active (the live list) directly. With active=[A,B,C],
    # A disconnecting (self.active.remove(A)) while this broadcast's own
    # await on A's send was in flight shifted the list to [B,C] -- but
    # the for-loop's own internal index had already advanced past
    # position 0, so it next visited index 1, which was now C, not B.
    # B silently never received that broadcast, with no exception raised
    # to even signal it. Reproduced here the same way: A's own send_text
    # triggers the real concurrent manager.disconnect(A) mid-await.
    manager = ConnectionManager()
    a, b, c = FakeWebSocket("a"), FakeWebSocket("b"), FakeWebSocket("c")
    manager.active = [a, b, c]

    async def disconnect_self_during_send(text):
        manager.disconnect(a)

    a.send_text = disconnect_self_during_send

    await manager.broadcast({"type": "update"})

    assert b.sent == [json.dumps({"type": "update"})]
    assert c.sent == [json.dumps({"type": "update"})]


async def test_broadcast_removes_a_dead_connection():
    manager = ConnectionManager()
    ok, broken = FakeWebSocket("ok"), FakeWebSocket("broken")

    async def raise_on_send(text):
        raise RuntimeError("connection reset")

    broken.send_text = raise_on_send
    manager.active = [ok, broken]

    await manager.broadcast({"type": "update"})

    assert broken not in manager.active
    assert ok in manager.active
