import concurrent.futures
import json
import math
import os

import httpx
import pytest

from app.services import feed_decoder as decoder


@pytest.fixture
def worker():
    worker = decoder.FeedDecoder()
    yield worker
    worker.close()


def test_worker_preserves_json_numbers_unicode_nulls_and_bom(worker):
    data = {'votes': 2**80, 'share': .5123456789012345, 'name': '候補者', 'null': None,
            'flag': True, 'text': 'x' * decoder.PROCESS_THRESHOLD}
    assert worker.decode(json.dumps(data).encode('utf-16')) == data
    assert worker.process.pid != os.getpid()
    assert math.isnan(worker.decode(b'{"unknown":NaN}')['unknown'])


def test_concurrent_requests_do_not_cross_wire_payloads_and_worker_restarts(worker):
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(worker.decode, [b'{"race":1}', b'{"race":2}', b'{"race":3}'])) == [{'race':1},{'race':2},{'race':3}]
    process = worker.process
    process.terminate()
    process.wait(timeout=5)
    assert worker.decode(b'{"race":4}') == {'race':4}
    assert worker.process.pid != process.pid
    current = worker.process
    worker.close()
    assert current.poll() is not None


def test_invalid_json_does_not_poison_next_response(worker):
    with pytest.raises(ValueError, match='Invalid JSON'):
        worker.decode(b'{not json}')
    assert worker.decode(b'{"votes":100}') == {'votes':100}


def test_large_response_is_not_json_decoded_in_parent(monkeypatch, worker):
    body = json.dumps({'votes': 123, 'text': 'x' * decoder.PROCESS_THRESHOLD}).encode()
    monkeypatch.setattr(decoder, '_decoder', worker)
    def forbidden(*args, **kwargs):
        raise AssertionError('large JSON must be decoded outside the server process')
    monkeypatch.setattr(json, 'loads', forbidden)
    assert decoder.decode_response(httpx.Response(200, content=body))['votes'] == 123


def test_small_response_uses_original_httpx_decoder(monkeypatch):
    response = httpx.Response(200, json={'votes': 5})
    calls = []
    monkeypatch.setattr(response, 'json', lambda: calls.append(1) or {'votes': 5})
    assert decoder.decode_response(response) == {'votes': 5} and calls == [1]
