"""Stage 7 of CODEBASE_AUDIT.md: background work must cover the cycle that is actually live (A18), the live socket must answer a client heartbeat (A09), and
background-built result files must be revalidated rather than served from a one-hour cache (A10). Frozen clocks, isolated in-memory databases."""
import asyncio
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base
from app.models.election import ElectionType, Office, OfficeType, Race, RaceStatus, State
from app.services import live_updater


def _factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)      # one shared connection: the poller reads from worker threads
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def _races(factory, rows):
    with factory() as db:
        db.add(State(fips="21", name="Kentucky", abbr="KY", timezone_ids="America/New_York"))
        db.flush()
        for i, (when, status) in enumerate(rows):
            office = Office(state_fips="21", type=OfficeType.GOVERNOR, district=str(i))
            db.add(office)
            db.flush()
            db.add(Race(office_id=office.id, election_type=ElectionType.GENERAL, election_date=when, status=status))
        db.commit()


# ---- A18: which election years the poller looks at ---------------------------------------------------------------------------------------
def test_a18_only_the_default_cycle_is_polled_while_2027_is_far_away():
    factory = _factory()
    _races(factory, [(date(2026, 11, 3), RaceStatus.UPCOMING), (date(2027, 5, 18), RaceStatus.UPCOMING), (date(2027, 11, 2), RaceStatus.UPCOMING)])
    with factory() as db:
        assert live_updater.cycle_years(db, datetime(2026, 10, 21, tzinfo=timezone.utc)) == [2026]


def test_a18_2027_joins_once_a_2027_race_is_near_or_past():
    factory = _factory()
    _races(factory, [(date(2026, 11, 3), RaceStatus.UPCOMING), (date(2027, 5, 18), RaceStatus.UPCOMING), (date(2027, 11, 2), RaceStatus.UPCOMING)])
    with factory() as db:
        assert live_updater.cycle_years(db, datetime(2027, 4, 20, tzinfo=timezone.utc)) == [2026, 2027]          # the May primary is within the lookahead
        assert live_updater.cycle_years(db, datetime(2027, 5, 19, tzinfo=timezone.utc)) == [2026, 2027]          # and stays while it is not called


def test_a18_called_races_and_far_future_years_do_not_extend_the_scope():
    factory = _factory()
    _races(factory, [(date(2027, 5, 18), RaceStatus.CALLED), (date(2028, 11, 7), RaceStatus.UPCOMING)])
    with factory() as db:
        assert live_updater.cycle_years(db, datetime(2027, 5, 20, tzinfo=timezone.utc)) == [2026]


def test_a18_each_cycle_year_is_polled_in_its_own_scoped_session(monkeypatch):
    factory = _factory()
    _races(factory, [(date(2026, 11, 3), RaceStatus.UPCOMING), (date(2027, 5, 18), RaceStatus.UPCOMING)])
    seen = []

    async def fake_poll_once(db, provider, broadcast, now=None):
        seen.append((db.info.get("election_year", 2026), now))

    monkeypatch.setattr(live_updater, "poll_once", fake_poll_once)
    monkeypatch.setattr(live_updater, "next_poll_interval", lambda db: timedelta(minutes=5) if db.info.get("election_year") == 2027 else timedelta(minutes=15))
    frozen = datetime(2027, 5, 1, tzinfo=timezone.utc)
    interval = asyncio.run(live_updater.poll_cycle(factory, object(), None, now=frozen))
    assert [y for y, _ in seen] == [2026, 2027] and all(n == frozen for _, n in seen)
    assert interval == timedelta(minutes=5)                                      # the tighter cadence of the cycle that needs it


def test_a18_one_failing_year_does_not_stop_the_other(monkeypatch):
    factory = _factory()
    _races(factory, [(date(2026, 11, 3), RaceStatus.UPCOMING), (date(2027, 5, 18), RaceStatus.UPCOMING)])
    polled = []

    async def fake_poll_once(db, provider, broadcast, now=None):
        year = db.info.get("election_year", 2026)
        polled.append(year)
        if year == 2026:
            raise RuntimeError("source down")

    monkeypatch.setattr(live_updater, "poll_once", fake_poll_once)
    monkeypatch.setattr(live_updater, "next_poll_interval", lambda db: timedelta(minutes=15))
    interval = asyncio.run(live_updater.poll_cycle(factory, object(), None, now=datetime(2027, 5, 1, tzinfo=timezone.utc)))
    assert polled == [2026, 2027]
    assert interval == live_updater.FAILURE_RETRY_INTERVAL                       # a failure is retried soon, not after the quiet interval


def test_a18_the_default_scope_still_hides_2027_from_ordinary_queries():
    factory = _factory()
    _races(factory, [(date(2026, 11, 3), RaceStatus.UPCOMING), (date(2027, 5, 18), RaceStatus.UPCOMING)])
    with factory() as db:
        assert db.query(Race).count() == 1                                          # unchanged: year isolation stays
        assert db.query(Race).execution_options(all_election_years=True).count() == 2


# ---- A09: the live socket answers a heartbeat -------------------------------------------------------------------------------------------
def test_a09_live_socket_answers_ping_with_pong():
    """Driven through the real handler with a scripted socket (a server that never answers would otherwise hang a test client)."""
    from fastapi import WebSocketDisconnect

    from app.api import routes_live

    class Scripted:
        def __init__(self, incoming):
            self.incoming, self.sent, self.accepted = list(incoming), [], False

        async def accept(self):
            self.accepted = True

        async def receive_text(self):
            if not self.incoming:
                raise WebSocketDisconnect()
            return self.incoming.pop(0)

        async def send_text(self, text):
            self.sent.append(text)

    ws = Scripted(['{"type": "ping"}', "not json", '{"type": "other"}', '{"type": "ping"}'])
    asyncio.run(routes_live.live_updates(ws))
    assert [__import__("json").loads(m) for m in ws.sent] == [{"type": "pong"}, {"type": "pong"}]
    assert ws not in routes_live.manager.active                                    # cleaned up on disconnect


# ---- A10: results built in the background are revalidated, geometry stays cached --------------------------------------------------------
@pytest.mark.parametrize("path", ["/static/data/sweden_results.json", "/static/data/morocco_election_results.json", "/static/data/israel_election_results.json",
                                   "/static/data/alberta_referendum.json"])
def test_a10_background_built_results_must_be_revalidated(path):
    from app.main import app

    resp = TestClient(app).get(path)
    assert resp.status_code == 200, path
    assert resp.headers["cache-control"] == "no-cache" and resp.headers.get("etag"), resp.headers


@pytest.mark.parametrize("path", ["/static/data/morocco_regions.geojson", "/static/css/style.css"])
def test_a10_geometry_and_assets_keep_the_one_hour_cache(path):
    from app.main import app

    assert TestClient(app).get(path).headers["cache-control"] == "public, max-age=3600"


def test_a10_a_changed_file_is_picked_up_through_its_etag():
    from app.main import app

    client = TestClient(app)
    first = client.get("/static/data/sweden_results.json")
    again = client.get("/static/data/sweden_results.json", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304                                                  # unchanged: revalidation costs no body
