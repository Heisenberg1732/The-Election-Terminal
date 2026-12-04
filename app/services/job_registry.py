"""Ownership, supervision and health state for the app's background work (CODEBASE_AUDIT.md A16/A32).

Before this module the lifespan started ~40 independent fire-and-forget tasks: one that crashed stayed dead without a trace until shutdown, a sweep that failed was
invisible, and cancelling a task awaiting asyncio.to_thread returned at once while its worker thread kept running (so a quick restart could overlap an old writer with a
new one). Here every background coroutine is owned by one registry which

  * supervises long-running loops: an exception that escapes one is recorded and the loop is restarted with bounded exponential backoff (CancelledError still ends it);
  * records one-shot jobs (startup sweeps, warm-ups): start, success or failure, duration;
  * runs worker threads through `to_thread`, which tracks them, so shutdown can wait (bounded) for in-flight writers and say which ones did not finish;
  * keeps last-start / last-success / last-error / duration / restarts per job, plus the event-loop lag, for the /api/ops/jobs health document.

A loop with no heartbeat is only known to be alive, not to have produced fresh data: `beat()` is how a loop reports a completed cycle and when the next one is due, and
only then can health call it stale. Nothing here labels data live or final -- it reports whether the workers that refresh it are running.
"""
from __future__ import annotations

import asyncio
import contextvars
import gc
import logging
import sys
import threading
import time
import traceback
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

RESTART_BACKOFF_START = 5.0
RESTART_BACKOFF_CAP = 300.0
HEALTHY_RUN_SECONDS = 60.0                  # a loop that ran this long before failing starts its backoff over
THREAD_DRAIN_SECONDS = 15.0                 # how long shutdown waits for in-flight worker threads
LAG_PROBE_SECONDS = 0.5
STALL_SECONDS = 0.75                        # the event loop this late is a stall every visitor feels: the watchdog records what each thread was doing
STALL_REPORT_GAP_SECONDS = 20.0             # at most one logged report this often (the kept list still counts every stall)
STALL_REPORTS_KEPT = 20
STALL_STACK_DEPTH = 8
LONG_CLEANUP_SECONDS = 0.25                 # a memory cleanup pass this long is felt by every visitor: counted, and the latest ones kept
# Python's own thresholds suit a small program. This one allocates in large bursts (a poll cycle reads tens of thousands of rows).
CLEANUP_THRESHOLDS = (20000, 20, 100)
_IDLE_FRAMES = ("wait", "_worker", "select", "_wait_for_tstate_lock", "_poll", "get", "accept")   # an innermost frame of these is a thread with nothing to do
STALL_LOOP_STACK_DEPTH = 40               # the loop's own stack is kept deeper: the line of this program that blocked it is far down under a library call
STALE_GRACE_SECONDS = 60.0                  # a beat may be this late (beyond twice the announced interval) before the job is called stale


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class JobState:
    name: str
    kind: str                                # "loop" | "oneshot"
    status: str = "pending"                  # pending | running | restarting | ok | failed | exited | cancelled
    started_at: datetime | None = None
    last_start: datetime | None = None
    last_success: datetime | None = None
    last_error: str | None = None
    last_error_at: datetime | None = None
    last_duration: float | None = None
    restarts: int = 0
    stale_after_monotonic: float | None = None  # set by beat(): after this moment without another beat the job is stale
    beating: bool = False
    task: asyncio.Task | None = field(default=None, repr=False)


class JobRegistry:
    def __init__(self) -> None:
        self.jobs: dict[str, JobState] = {}
        self._threads: dict[int, tuple[str, float]] = {}
        self._thread_lock = threading.Lock()
        self._thread_seq = 0
        self.loop_lag_max = 0.0
        self.loop_lag_last = 0.0
        self.unfinished_threads: list[str] = []
        self.stalls: deque[dict] = deque(maxlen=STALL_REPORTS_KEPT)
        self.stall_count = 0
        self._loop_beat: float | None = None
        self._loop_thread: int | None = None
        self._watchdog: threading.Thread | None = None
        self.cleanup_passes = [0, 0, 0]                          # Python's memory cleanup, by generation: it stops every thread while it runs
        self.cleanup_seconds = [0.0, 0.0, 0.0]
        self.cleanup_longest = [0.0, 0.0, 0.0]
        self.long_cleanups: deque[dict] = deque(maxlen=STALL_REPORTS_KEPT)
        self.set_aside_objects = 0
        self._cleanup_began = 0.0

    # ---- lifecycle -----------------------------------------------------------------------------------------------------------------------------------------
    def reset(self) -> None:
        """A fresh start (the lifespan calls this first, so repeated start/stop in one process begins from a clean state)."""
        self.jobs.clear()
        self.loop_lag_max = self.loop_lag_last = 0.0
        self.unfinished_threads = []
        self.stalls.clear()
        self.stall_count = 0

    def _register(self, name: str, kind: str) -> JobState:
        if name in self.jobs and self.jobs[name].task is not None and not self.jobs[name].task.done():
            raise ValueError(f"background job {name!r} is already running")
        state = JobState(name=name, kind=kind, started_at=_now())
        self.jobs[name] = state
        return state

    def spawn_loop(self, name: str, factory: Callable[[], Awaitable[Any]]) -> asyncio.Task:
        """Run `factory()` (a never-ending coroutine) under supervision."""
        state = self._register(name, "loop")
        state.task = asyncio.create_task(self._supervise(state, factory), name=f"job:{name}")
        return state.task

    def spawn_once(self, name: str, factory: Callable[[], Awaitable[Any]]) -> asyncio.Task:
        """Run `factory()` once, recording how it ended."""
        state = self._register(name, "oneshot")
        state.task = asyncio.create_task(self._run_once(state, factory), name=f"job:{name}")
        return state.task

    async def _run_once(self, state: JobState, factory: Callable[[], Awaitable[Any]]) -> None:
        state.status, state.last_start = "running", _now()
        started = time.monotonic()
        try:
            await factory()
        except asyncio.CancelledError:
            state.status = "cancelled"
            raise
        except Exception as exc:
            self._record_error(state, exc)
            state.status = "failed"
            logger.exception("Background job %s failed", state.name)
        else:
            state.status, state.last_success = "ok", _now()
        finally:
            state.last_duration = time.monotonic() - started

    async def _supervise(self, state: JobState, factory: Callable[[], Awaitable[Any]]) -> None:
        backoff = RESTART_BACKOFF_START
        while True:
            state.status, state.last_start = "running", _now()
            started = time.monotonic()
            try:
                await factory()
            except asyncio.CancelledError:
                state.status = "cancelled"
                raise
            except Exception as exc:
                self._record_error(state, exc)
                state.last_duration = time.monotonic() - started
                if time.monotonic() - started >= HEALTHY_RUN_SECONDS:
                    backoff = RESTART_BACKOFF_START
                state.restarts += 1
                state.status = "restarting"
                logger.exception("Background loop %s crashed -- restarting in %.0fs", state.name, backoff)
                try:
                    await asyncio.sleep(backoff)
                except asyncio.CancelledError:
                    state.status = "cancelled"
                    raise
                backoff = min(backoff * 2, RESTART_BACKOFF_CAP)
            else:
                state.status = "exited"                           # a "forever" loop that returned: recorded, not silently restarted
                state.last_duration = time.monotonic() - started
                return

    @staticmethod
    def _record_error(state: JobState, exc: BaseException) -> None:
        state.last_error = f"{type(exc).__name__}: {exc}"[:500]
        state.last_error_at = _now()

    # ---- heartbeat -----------------------------------------------------------------------------------------------------------------------------------------
    def beat(self, name: str, *, error: BaseException | None = None, next_in_seconds: float | None = None) -> None:
        """A loop reports one completed cycle (or a failed one) and, optionally, when the next is due, which is what lets health call it stale."""
        state = self.jobs.get(name)
        if state is None:
            return
        state.beating = True
        if error is None:
            state.last_success = _now()
        else:
            self._record_error(state, error)
        state.stale_after_monotonic = None if next_in_seconds is None else time.monotonic() + 2 * next_in_seconds + STALE_GRACE_SECONDS

    # ---- worker threads ------------------------------------------------------------------------------------------------------------------------------------
    async def to_thread(self, name: str, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """asyncio.to_thread, but the worker is tracked until it actually finishes -- cancelling the awaiting task does not stop the thread, and shutdown needs to
        know whether any are still running."""
        with self._thread_lock:
            self._thread_seq += 1
            token = self._thread_seq
            self._threads[token] = (name, time.monotonic())
        ctx = contextvars.copy_context()

        def run() -> Any:
            try:
                return ctx.run(func, *args, **kwargs)
            finally:
                with self._thread_lock:
                    self._threads.pop(token, None)

        return await asyncio.get_running_loop().run_in_executor(None, run)

    def threads_in_flight(self) -> list[str]:
        with self._thread_lock:
            return sorted(name for name, _started in self._threads.values())

    async def run_async_builder(self, name: str, builder: Callable[..., Any]) -> Any:
        """Run an independent ingestion pipeline off the HTTP event loop.

        These builders create/close their own async clients but also perform
        synchronous requests, parsing and atomic JSON writes. Do not use this
        for coroutines sharing a server-loop client, lock or database session.
        The existing worker tracking also preserves shutdown/drain behavior.
        """
        return await self.to_thread(name, lambda: asyncio.run(builder()))

    # ---- event-loop lag ------------------------------------------------------------------------------------------------------------------------------------
    async def _lag_probe(self) -> None:
        self._loop_thread = threading.get_ident()
        try:
            while True:
                before = self._loop_beat = time.monotonic()
                await asyncio.sleep(LAG_PROBE_SECONDS)
                lag = max(0.0, time.monotonic() - before - LAG_PROBE_SECONDS)
                self.loop_lag_last = lag
                self.loop_lag_max = max(self.loop_lag_max, lag)
        finally:
            self._loop_beat = None                              # stopped: the watchdog thread ends instead of reporting a stall that is a shutdown

    def _time_cleanup(self, phase: str, info: dict) -> None:
        if phase == "start":
            self._cleanup_began = time.perf_counter()
            return
        took, generation = time.perf_counter() - self._cleanup_began, info.get("generation", 2)
        self.cleanup_passes[generation] += 1
        self.cleanup_seconds[generation] += took
        self.cleanup_longest[generation] = max(self.cleanup_longest[generation], took)
        if took >= LONG_CLEANUP_SECONDS:
            self.long_cleanups.append({"at": _now().isoformat(), "seconds": round(took, 2), "generation": generation})

    def set_long_lived_objects_aside(self) -> int:
        """Once the map data is cached, leave it out of later memory cleanups. Measured on the server (2026-12-03): searching 2.7 million long-lived objects
        (boundaries, rosters) again made each full cleanup take 1.2-1.7 seconds, several times a minute, and nothing could answer meanwhile. After
        setting them aside no full cleanup was long."""
        gc.collect()
        gc.freeze()
        gc.set_threshold(*CLEANUP_THRESHOLDS)
        self.set_aside_objects = gc.get_freeze_count()
        return self.set_aside_objects

    def start_lag_probe(self) -> asyncio.Task:
        if self._time_cleanup not in gc.callbacks:
            gc.callbacks.append(self._time_cleanup)
        task = self.spawn_loop("event_loop_lag_probe", self._lag_probe)
        if self._watchdog is None or not self._watchdog.is_alive():
            self._watchdog = threading.Thread(target=self._watch_loop, name="event-loop-watchdog", daemon=True)
            self._watchdog.start()
        return task

    def _watch_loop(self) -> None:
        """A thread beside the event loop: when the probe's beat is overdue, record where every thread is, which is what says WHAT held the loop up."""
        seen, reported, started = None, 0.0, False
        deadline = time.monotonic() + 30
        while True:
            time.sleep(0.2)
            beat = self._loop_beat
            if beat is None:
                if started or time.monotonic() > deadline:
                    return
                continue
            started = True
            late = time.monotonic() - beat - LAG_PROBE_SECONDS
            if late < STALL_SECONDS or beat == seen:
                continue
            seen = beat
            self.stall_count += 1
            report = {"at": _now().isoformat(), "late_seconds": round(late, 2), "threads": self._thread_stacks()}
            self.stalls.append(report)
            if time.monotonic() - reported >= STALL_REPORT_GAP_SECONDS:
                reported = time.monotonic()
                detail = chr(10).join(f"  [{name}] " + " <- ".join(frames) for name, frames in report["threads"].items())
                logger.warning("Event loop stalled for %.1fs (stall %d): %s", late, self.stall_count, detail)

    def _thread_stacks(self) -> dict[str, list[str]]:
        """The innermost frames of the loop's thread and of every other thread doing something (an idle pool worker says nothing)."""
        names = {t.ident: t.name for t in threading.enumerate()}
        out: dict[str, list[str]] = {}
        for ident, frame in sys._current_frames().items():
            if ident == threading.get_ident():
                continue
            depth = STALL_LOOP_STACK_DEPTH if ident == self._loop_thread else STALL_STACK_DEPTH
            frames = [f"{f.filename.replace(chr(92), '/').rsplit('/', 2)[-2]}/{f.filename.replace(chr(92), '/').rsplit('/', 1)[-1]}:{f.lineno} {f.name}"
                      for f in reversed(traceback.extract_stack(frame, limit=depth))]
            if ident == self._loop_thread:
                out["event loop"] = frames
            elif frames and not frames[0].rsplit(" ", 1)[-1] in ("wait", "_worker", "select", "_wait_for_tstate_lock"):
                out[f"{names.get(ident, 'thread')} {ident}"] = frames
        return out

    def sample(self, seconds: float, per_second: int = 40) -> dict:
        """Where the program's threads are spending their time, sampled for a few seconds: the innermost line of each busy thread, and which lines of this
        program were somewhere on its stack. A busy thread holds up every request, because Python runs one of them at a time."""
        own, ours, here = Counter(), Counter(), threading.get_ident()
        ticks, busy, end = 0, 0, time.monotonic() + seconds
        while time.monotonic() < end:
            ticks += 1
            for ident, frame in sys._current_frames().items():
                if ident == here or frame.f_code.co_name in _IDLE_FRAMES:
                    continue
                busy += 1
                seen = set()
                for index, (at, line) in enumerate(traceback.walk_stack(frame)):
                    path = at.f_code.co_filename.replace(chr(92), "/")
                    where = f"{'/'.join(path.rsplit('/', 2)[-2:])}:{line} {at.f_code.co_name}"
                    if index == 0:
                        own[where] += 1
                    if ("/app/" in path or "/ingestion/" in path) and "site-packages" not in path and where not in seen:
                        seen.add(where)
                        ours[where] += 1
            time.sleep(1.0 / per_second)
        return {"samples": ticks, "busy_threads_per_sample": round(busy / max(ticks, 1), 2), "innermost": own.most_common(30), "this_program": ours.most_common(60)}

    # ---- shutdown ------------------------------------------------------------------------------------------------------------------------------------------
    async def shutdown(self, thread_timeout: float = THREAD_DRAIN_SECONDS) -> list[str]:
        """Cancel every job, wait for the tasks, then wait (bounded) for tracked worker threads so a restart cannot overlap an old writer. Returns the names of
        threads that were still running at the deadline (also kept in `unfinished_threads` and logged)."""
        if self._time_cleanup in gc.callbacks:
            gc.callbacks.remove(self._time_cleanup)
        tasks = [s.task for s in self.jobs.values() if s.task is not None]
        for task in tasks:
            task.cancel()
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for task, result in zip(tasks, results):
            if isinstance(result, BaseException) and not isinstance(result, asyncio.CancelledError):
                logger.error("Background task %s raised during shutdown", task.get_name(), exc_info=result)
        deadline = time.monotonic() + thread_timeout
        while self.threads_in_flight() and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        self.unfinished_threads = self.threads_in_flight()
        if self.unfinished_threads:
            logger.warning("Shutdown deadline reached with worker threads still running: %s", self.unfinished_threads)
        return self.unfinished_threads

    # ---- health --------------------------------------------------------------------------------------------------------------------------------------------
    def snapshot(self) -> dict:
        mono = time.monotonic()
        jobs = {}
        failed: list[str] = []
        stale: list[str] = []
        for name, s in sorted(self.jobs.items()):
            problem = None
            if s.status in ("failed", "restarting"):
                problem = "failed"
            elif s.status == "exited":
                problem = "failed"                                   # a forever-loop that ended is not healthy
            elif s.beating and s.stale_after_monotonic is not None and s.status == "running" and mono > s.stale_after_monotonic:
                problem = "stale"
            if problem == "failed":
                failed.append(name)
            elif problem == "stale":
                stale.append(name)
            jobs[name] = {
                "kind": s.kind,
                "status": s.status,
                "problem": problem,
                "restarts": s.restarts,
                "last_start": s.last_start.isoformat() if s.last_start else None,
                "last_success": s.last_success.isoformat() if s.last_success else None,
                "last_error": s.last_error,
                "last_error_at": s.last_error_at.isoformat() if s.last_error_at else None,
                "last_duration_seconds": None if s.last_duration is None else round(s.last_duration, 3),
                "reports_cycles": s.beating,
            }
        in_flight = self.threads_in_flight()
        return {
            "http": "ok",
            "workers_ok": not failed and not stale,
            "failed_jobs": failed,
            "stale_jobs": stale,
            "threads_in_flight": in_flight,
            "unfinished_threads_at_last_shutdown": self.unfinished_threads,
            "event_loop_lag_seconds": {"last": round(self.loop_lag_last, 4), "max": round(self.loop_lag_max, 4)},
            "event_loop_stalls": {"count": self.stall_count, "recent": list(self.stalls)},
            "memory_cleanup": {"passes": list(self.cleanup_passes), "seconds": [round(v, 2) for v in self.cleanup_seconds],
                               "longest_seconds": [round(v, 3) for v in self.cleanup_longest], "long_passes": list(self.long_cleanups),
                               "objects_set_aside": self.set_aside_objects},
            "note": "A job without reports_cycles is known to be running, not to have refreshed its data recently.",
            "jobs": jobs,
        }


jobs = JobRegistry()
