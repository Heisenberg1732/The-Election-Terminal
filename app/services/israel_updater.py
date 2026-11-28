"""Recurring live-refresh loop for the 2026 Israeli legislative (Knesset)
election, the same self-rescheduling asyncio.create_task pattern as
app/services/live_updater.py / sweden_updater.py / russia_duma_updater.py.

Real polling cadence, mirroring russia_duma_updater.py's own real
calendar/data-shape-driven approach (Israel has no single "still
counting" flag on its own source page any more than Russia's does):
  - UPCOMING_INTERVAL before 2026-10-27: the real party roster rarely
    changes this close to a real list-finalization deadline (2026-09-27,
    see israel_client.py's own module docstring), so no need to poll
    often.
  - LIVE_INTERVAL from 2026-10-27 through the real declaration grace
    window (see DECLARATION_GRACE_END): counting/declaration is
    happening.
  - FINAL_INTERVAL once that grace window has passed AND the page's own
    real {{Election results}} template has actually appeared (never
    backed off on a real data outage that just looks like "nothing
    posted yet") -- a real, certified Knesset result essentially never
    changes afterward, but still worth an occasional recheck (same
    "never fully stop" reasoning as live_updater's own ALL_CALLED_INTERVAL).
"""
from __future__ import annotations

import asyncio
from app.services.job_registry import jobs
import logging
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from ingestion.build_israel_election_results import build_and_write_all

logger = logging.getLogger(__name__)

ELECTION_DAY = date(2026, 10, 27)
# A few real days of grace past real election day for declaration/
# certification to actually finish -- same real precedent-based margin
# as russia_duma_updater.py's own DECLARATION_GRACE_END.
DECLARATION_GRACE_END = date(2026, 10, 31)

UPCOMING_INTERVAL = timedelta(hours=6)
LIVE_INTERVAL = timedelta(minutes=2)
FINAL_INTERVAL = timedelta(hours=6)


JERUSALEM = ZoneInfo("Asia/Jerusalem")
ERROR_BACKOFF_START = timedelta(minutes=1)
ERROR_BACKOFF_CAP = timedelta(minutes=15)
_wake_event: asyncio.Event | None = None
_last_snapshot: str | None = None


def request_refresh(snapshot_id: str) -> bool:
    """Coalesce repeated captures; a new validated snapshot wakes the updater."""
    global _last_snapshot
    if snapshot_id == _last_snapshot:
        return False
    _last_snapshot = snapshot_id
    if _wake_event is not None:
        _wake_event.set()
    return True


def next_interval(now: datetime, is_final: bool, failures: int = 0) -> timedelta:
    """Wait before the next cycle, from Jerusalem's calendar day (never the host's date). Pure, so it replays in tests. Failures back off exponentially up to 15 minutes, and a
    source outage never makes a live election look finished."""
    if failures:
        return min(ERROR_BACKOFF_START * (2 ** (failures - 1)), ERROR_BACKOFF_CAP)
    today = now.astimezone(JERUSALEM).date()
    if today < ELECTION_DAY:
        return UPCOMING_INTERVAL
    if today <= DECLARATION_GRACE_END or not is_final:
        return LIVE_INTERVAL
    return FINAL_INTERVAL


async def refresh_once(failures: int = 0) -> tuple[timedelta, int]:
    """One refresh; returns (wait before the next one, consecutive failures). A fetch/network failure is logged, never fatal -- the last good file stays in place."""
    now = datetime.now(timezone.utc)
    try:
        results_json = await jobs.run_async_builder("israel_refresh", build_and_write_all)
    except Exception:
        logger.exception("Israel Knesset live-refresh sweep failed")
        failures += 1
        return next_interval(now, False, failures), failures
    return next_interval(now, bool(results_json.get("isFinal"))), 0


async def run_forever() -> None:
    """Long-running loop; schedule with asyncio.create_task(run_forever()) at startup."""
    global _wake_event
    wake = asyncio.Event()
    _wake_event = wake
    failures = 0
    try:
        while True:
            wake.clear()
            interval, failures = await refresh_once(failures)
            try:
                await asyncio.wait_for(wake.wait(), timeout=interval.total_seconds())
            except asyncio.TimeoutError:
                pass
    finally:
        if _wake_event is wake:
            _wake_event = None
