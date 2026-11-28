"""Background refreshes must leave the HTTP/WebSocket event loop responsive."""
import asyncio
import importlib
import time
from types import SimpleNamespace
import pytest
from sqlalchemy import inspect
from sqlalchemy.orm import sessionmaker
from app.models.election import County, ElectionType
from app.services.results_provider import ClarityResultsProvider, EnhancedVotingResultsProvider, MichiganCountyResultsProvider
from tests.test_polling_service import _make_db, _make_race


async def heartbeat_during(awaitable):
    ticks = []
    async def beat():
        while True:
            ticks.append(time.monotonic())
            await asyncio.sleep(.005)
    task = asyncio.create_task(beat())
    try:
        await asyncio.sleep(0)
        result = await awaitable
        assert len(ticks) >= 3, 'background work blocked the event loop'
        return result
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize('module,result', [
    ('sweden_updater', {'rakningstillfalle':'slutlig'}),
    ('russia_duma_updater', []), ('morocco_updater', []),
    ('israel_updater', {'isFinal':False}),
    ('uk_holborn_stpancras_updater', SimpleNamespace(declared=False)),
])
async def test_builders_with_blocking_io_leave_loop_available(monkeypatch, module, result):
    updater = importlib.import_module('app.services.'+module)
    async def build():
        time.sleep(.12)  # synchronous HTTP/parsing/write work inside an async builder
        return result
    monkeypatch.setattr(updater, 'build_and_write_all', build)
    assert await heartbeat_during(updater.refresh_once()) is not None


@pytest.mark.parametrize('kind', [ClarityResultsProvider, EnhancedVotingResultsProvider, MichiganCountyResultsProvider])
async def test_provider_config_io_leaves_loop_available(monkeypatch, kind):
    provider = kind(lambda: None)
    def configs():
        time.sleep(.12)
        return {}
    monkeypatch.setattr(provider, '_configs', configs)
    race = SimpleNamespace(office=SimpleNamespace(state_fips='26'), election_type=ElectionType.GENERAL)
    assert await heartbeat_during(provider.fetch_results(race)) is None


async def test_concurrent_provider_reads_share_one_config_load():
    reads = []
    class FakeDB:
        def query(self, _):
            return self
        def all(self):
            reads.append(1);time.sleep(.05);return []
        def close(self):
            pass
    provider = ClarityResultsProvider(FakeDB)
    race = SimpleNamespace(office=SimpleNamespace(state_fips='26'))
    assert await asyncio.gather(*(provider.fetch_results(race) for _ in range(6))) == [None]*6
    assert len(reads) == 1


def test_provider_county_lookup_does_not_load_geometry():
    db = _make_db()
    try:
        _make_race(db)
        db.add(County(fips='33001', state_fips='33', name='Test county', geometry_geojson='{}'))
        db.commit()
        provider = ClarityResultsProvider(sessionmaker(bind=db.get_bind()))
        county = provider._counties('33')['Test county']
        assert (county.fips, county.name, county.state_fips) == ('33001', 'Test county', '33')
        assert 'geometry_geojson' in inspect(county).unloaded
    finally:
        db.close()


async def test_lazy_client_initialization_is_shared_and_does_not_block_loop():
    class CountingProvider(ClarityResultsProvider):
        creations = 0
        def _client(self):
            if self._http_client is None:
                self.creations += 1
                time.sleep(.12)  # TLS context / certificate loading
            return super()._client()
    provider = CountingProvider(lambda: None)
    try:
        clients = await heartbeat_during(asyncio.gather(*(provider._ready_client() for _ in range(6))))
        assert provider.creations == 1
        assert all(client is clients[0] for client in clients)
    finally:
        await provider.aclose()


async def test_worker_created_client_can_request_on_the_server_loop():
    async def reply(reader, writer):
        try:
            await reader.readuntil(b'\r\n\r\n')
            writer.write(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok')
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()
    server = await asyncio.start_server(reply, '127.0.0.1', 0)
    provider = ClarityResultsProvider(lambda: None)
    try:
        client = await provider._ready_client()
        response = await client.get(f'http://127.0.0.1:{server.sockets[0].getsockname()[1]}/')
        assert response.status_code == 200 and response.text == 'ok'
    finally:
        await provider.aclose()
        server.close()
        await server.wait_closed()
