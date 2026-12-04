"""Stage 10 of CODEBASE_AUDIT.md (A16/A32/A33): background jobs are owned, supervised and visible. Fault injection against the job registry: a crashing loop,
a failing sweep, a database lock, a source timeout, a worker thread that outlives its cancelled task, repeated start/stop, and owned-vs-injected HTTP clients."""
import asyncio
import threading
import time

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from app.services import job_registry
from app.services.job_registry import JobRegistry


@pytest.fixture(autouse=True)
def fast_timing(monkeypatch):
    monkeypatch.setattr(job_registry, "RESTART_BACKOFF_START", 0.01)
    monkeypatch.setattr(job_registry, "RESTART_BACKOFF_CAP", 0.02)


async def wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.01)
    return False


async def test_a_loop_that_crashes_is_restarted_and_the_failure_is_recorded():
    reg = JobRegistry()
    attempts = []

    async def flaky():
        attempts.append(1)
        if len(attempts) < 3:
            raise httpx.ReadTimeout("source timed out")          # source timeout, twice
        await asyncio.sleep(3600)

    reg.spawn_loop("flaky", flaky)
    assert await wait_until(lambda: len(attempts) >= 3)
    state = reg.snapshot()["jobs"]["flaky"]
    assert state["restarts"] == 2 and state["status"] == "running" and "ReadTimeout" in state["last_error"]
    await reg.shutdown()


async def test_a_loop_waiting_to_restart_is_reported_failed(monkeypatch):
    monkeypatch.setattr(job_registry, "RESTART_BACKOFF_START", 30.0)
    reg = JobRegistry()

    async def broken():
        raise ValueError("malformed response")

    reg.spawn_loop("broken", broken)
    assert await wait_until(lambda: reg.jobs["broken"].status == "restarting")
    health = reg.snapshot()
    assert health["failed_jobs"] == ["broken"] and health["workers_ok"] is False and "malformed response" in health["jobs"]["broken"]["last_error"]
    await reg.shutdown()


async def test_a_loop_that_returns_is_not_called_healthy():
    reg = JobRegistry()

    async def returns():
        return None

    task = reg.spawn_loop("returns", returns)
    await task
    assert reg.snapshot()["failed_jobs"] == ["returns"]


async def test_one_shot_jobs_record_success_failure_and_duration():
    reg = JobRegistry()

    async def fine():
        await asyncio.sleep(0.02)

    async def locked():
        raise OperationalError("UPDATE races ...", {}, Exception("database is locked"))

    await reg.spawn_once("sweep_ok", fine)
    await reg.spawn_once("sweep_locked", locked)             # the failure is recorded, not raised out of the task
    jobs = reg.snapshot()["jobs"]
    assert jobs["sweep_ok"]["status"] == "ok" and jobs["sweep_ok"]["last_success"] and jobs["sweep_ok"]["last_duration_seconds"] >= 0.01
    assert jobs["sweep_locked"]["status"] == "failed" and "database is locked" in jobs["sweep_locked"]["last_error"] and jobs["sweep_locked"]["last_success"] is None
    assert reg.snapshot()["failed_jobs"] == ["sweep_locked"]


async def test_a_cycle_reporting_loop_that_goes_quiet_is_stale(monkeypatch):
    monkeypatch.setattr(job_registry, "STALE_GRACE_SECONDS", 0.0)
    reg = JobRegistry()

    async def quiet():
        reg.beat("quiet", next_in_seconds=0.02)
        await asyncio.sleep(3600)

    reg.spawn_loop("quiet", quiet)
    assert await wait_until(lambda: reg.jobs["quiet"].beating)
    assert reg.snapshot()["stale_jobs"] == []                      # just reported: fine
    await asyncio.sleep(0.15)                                      # more than twice the announced interval with no further beat
    health = reg.snapshot()
    assert health["stale_jobs"] == ["quiet"] and health["workers_ok"] is False
    await reg.shutdown()


async def test_a_worker_that_outlives_its_cancelled_task_is_waited_for_and_reported():
    reg = JobRegistry()
    finished = threading.Event()

    def slow_writer():
        time.sleep(0.4)
        finished.set()

    async def job():
        await reg.to_thread("slow_writer", slow_writer)

    reg.spawn_once("writes", job)
    assert await wait_until(lambda: reg.threads_in_flight() == ["slow_writer"])
    unfinished = await reg.shutdown(thread_timeout=0.05)              # deadline shorter than the worker: it is reported, not silently abandoned
    assert unfinished == ["slow_writer"] and not finished.is_set()
    assert reg.snapshot()["unfinished_threads_at_last_shutdown"] == ["slow_writer"]
    assert await wait_until(finished.is_set)
    assert reg.threads_in_flight() == []


async def test_shutdown_waits_for_a_worker_that_finishes_within_the_deadline():
    reg = JobRegistry()
    finished = threading.Event()

    def writer():
        time.sleep(0.2)
        finished.set()

    reg.spawn_once("writes", lambda: reg.to_thread("writer", writer))
    assert await wait_until(lambda: reg.threads_in_flight() == ["writer"])
    assert await reg.shutdown(thread_timeout=3.0) == []
    assert finished.is_set()                                          # nothing is still writing when shutdown returns


async def test_repeated_start_and_stop_leaves_no_tasks_or_threads():
    reg = JobRegistry()
    before = {t for t in asyncio.all_tasks()}
    for _ in range(3):
        reg.reset()
        reg.start_lag_probe()
        reg.spawn_loop("loop", lambda: asyncio.sleep(3600))
        reg.spawn_once("once", lambda: reg.to_thread("blocking", time.sleep, 0.05))
        await asyncio.sleep(0.02)
        assert await reg.shutdown(thread_timeout=2.0) == []
    leftover = {t for t in asyncio.all_tasks() if not t.done()} - before - {asyncio.current_task()}
    assert leftover == set() and reg.threads_in_flight() == []


async def test_event_loop_lag_is_measured(monkeypatch):
    monkeypatch.setattr(job_registry, "LAG_PROBE_SECONDS", 0.02)
    reg = JobRegistry()
    reg.start_lag_probe()
    await asyncio.sleep(0.05)
    time.sleep(0.15)                                                   # block the loop on purpose
    await asyncio.sleep(0.06)
    assert reg.snapshot()["event_loop_lag_seconds"]["max"] >= 0.1
    await reg.shutdown()


def _holds_up_the_loop():
    time.sleep(0.6)


async def test_a_stalled_loop_records_what_held_it_up(monkeypatch):
    monkeypatch.setattr(job_registry, "LAG_PROBE_SECONDS", 0.02)
    monkeypatch.setattr(job_registry, "STALL_SECONDS", 0.2)
    reg = JobRegistry()
    reg.start_lag_probe()
    await asyncio.sleep(0.3)
    _holds_up_the_loop()                                                # block the loop on purpose
    await asyncio.sleep(0.1)
    stalls = reg.snapshot()["event_loop_stalls"]
    assert stalls["count"] == 1
    assert any("_holds_up_the_loop" in frame for frame in stalls["recent"][0]["threads"]["event loop"])
    await reg.shutdown()
    reg._watchdog.join(2.0)
    assert not reg._watchdog.is_alive()


async def test_memory_cleanup_is_timed_and_long_lived_data_is_set_aside(monkeypatch):
    import gc

    monkeypatch.setattr(job_registry, "LONG_CLEANUP_SECONDS", 0.0)
    thresholds = gc.get_threshold()
    reg = JobRegistry()
    reg.start_lag_probe()
    try:
        assert reg.set_long_lived_objects_aside() > 0
        cleanup = reg.snapshot()["memory_cleanup"]
        assert cleanup["passes"][2] >= 1 and cleanup["long_passes"] and cleanup["objects_set_aside"] > 0
    finally:
        gc.unfreeze()
        gc.set_threshold(*thresholds)
        await reg.shutdown()
    assert reg._time_cleanup not in gc.callbacks


async def test_the_live_poller_survives_a_failed_cycle_and_reports_it(monkeypatch):
    """A429/timeout inside a cycle must not stop the loop, and the health document must show both the error and, after, the recovery."""
    from app.services import live_updater

    reg = JobRegistry()
    monkeypatch.setattr(live_updater, "jobs", reg)
    monkeypatch.setattr(live_updater, "FAILURE_RETRY_INTERVAL", __import__("datetime").timedelta(seconds=0.01))
    calls = []

    async def fake_cycle(*_a):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.HTTPStatusError("429", request=httpx.Request("GET", "http://x"), response=httpx.Response(429))
        return __import__("datetime").timedelta(seconds=0.01)

    monkeypatch.setattr(live_updater, "poll_cycle", fake_cycle)
    reg.spawn_loop("live_results", lambda: live_updater.run_forever(None, None, None))
    assert await wait_until(lambda: len(calls) >= 3)
    job = reg.snapshot()["jobs"]["live_results"]
    assert "HTTPStatusError" in job["last_error"] and job["last_success"] and job["reports_cycles"] and job["status"] == "running"
    await reg.shutdown()


# ---- A33: owned HTTP clients -----------------------------------------------------------------------------------------------------------------------------
async def test_provider_closes_only_the_client_it_created():
    from app.services.results_provider import ClarityResultsProvider, CompositeResultsProvider

    owned = ClarityResultsProvider(lambda: None)
    created = owned._client()
    assert owned._owns_http_client is True and not created.is_closed
    injected = httpx.AsyncClient()

    from app.services.results_provider import EnhancedVotingResultsProvider

    borrowed = EnhancedVotingResultsProvider(lambda: None, http_client=injected)
    await CompositeResultsProvider([owned, borrowed]).aclose()
    assert created.is_closed                                           # created lazily by the provider: closed
    assert not injected.is_closed                                      # handed in by the caller: left alone
    await owned.aclose()                                               # closing twice is harmless
    await injected.aclose()


async def test_a_provider_that_fails_to_close_does_not_stop_the_others():
    from app.services.results_provider import CompositeResultsProvider, UnavailableResultsProvider

    class Bad(UnavailableResultsProvider):
        async def aclose(self):
            raise RuntimeError("boom")

    good = UnavailableResultsProvider()
    closed = []
    good.aclose = lambda: closed.append(1) or asyncio.sleep(0)         # type: ignore[assignment]
    await CompositeResultsProvider([Bad(), good]).aclose()
    assert closed == [1]


# ---- endpoint ---------------------------------------------------------------------------------------------------------------------------------------------
def test_jobs_health_endpoint_exposes_the_snapshot():
    from fastapi.testclient import TestClient

    from app.main import app

    body = TestClient(app).get("/api/ops/jobs").json()               # no lifespan started: an empty but well-formed document
    assert body["http"] == "ok" and {"workers_ok", "failed_jobs", "stale_jobs", "threads_in_flight", "event_loop_lag_seconds", "jobs"} <= set(body)
