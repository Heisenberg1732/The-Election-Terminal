"""Continue checking live feeds; only skip decoding byte-identical 200 bodies."""
from datetime import datetime, timezone
import json

import httpx
import pytest

from app.services.live_priority import LivePriorityResultsProvider
from tests.test_live_priority import Dummy


@pytest.mark.asyncio
async def test_unchanged_body_reuses_decode_but_changed_body_is_immediately_used(monkeypatch):
    decodes = []
    original = httpx.Response.json
    def decode(response, **kwargs):
        decodes.append(1)
        return original(response, **kwargs)
    monkeypatch.setattr(httpx.Response, 'json', decode)
    body = {'votes': 100}
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=json.dumps(body).encode()))) as http:
        provider = LivePriorityResultsProvider(Dummy(), Dummy(), http)
        provider.BULK_TTL = 0
        first, first_time = await provider._national('HOUSE')
        same, checked_time = await provider._national('HOUSE')
        assert same is first and first == {'votes': 100}
        assert checked_time >= first_time and checked_time <= datetime.now(timezone.utc)
        assert provider.requests == 2 and len(decodes) == 1
        body['votes'] = 120
        changed, _ = await provider._national('HOUSE')
        assert changed == {'votes': 120} and changed is not first
        assert provider.requests == 3 and len(decodes) == 2
