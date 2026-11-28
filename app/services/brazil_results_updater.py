"""Recurring producer of Brazil's official results (brazil_election_results.json) from TSE's own files -- see ingestion/build_brazil_results.py and app/services/tse_results.py.

One job, registered once in app/main.py. Scheduling is source-aware and uses Brasilia time, never the host's date or a fixed UTC offset:
  * before the runoff: restrained probes (the file exists and is empty until counting starts) -- every 30 minutes, every 10 the day before, every minute on election day;
  * while TSE is counting: every 30 seconds. TSE's CDN caches each file for about a minute, so faster polling would only repeat the same answer; an unchanged file costs one 304;
  * totalised, not yet final: every minute; final: every 15 minutes for three days (late corrections), then every 6 hours;
  * a block (403/429) means 10 quiet minutes; other failures back off exponentially up to 5 minutes. A source outage never makes a live election look finished or stops retrying.
The 99.9%-reporting shortcut of the old loop is gone: a completeness percentage is not the authority's own finality flag.
"""
from __future__ import annotations

import asyncio
import logging
import random
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from ingestion.build_brazil_results import build_and_write_all

logger = logging.getLogger(__name__)

BRASILIA = ZoneInfo("America/Sao_Paulo")
ROUND1_VOTING_DAY = date(2026, 10, 4)
ROUND2_VOTING_DAY = date(2026, 10, 25)

PRE_ELECTION_INTERVAL = timedelta(minutes=30)
DAY_BEFORE_INTERVAL = timedelta(minutes=10)
ELECTION_DAY_PROBE_INTERVAL = timedelta(minutes=1)
COUNTING_INTERVAL = timedelta(seconds=30)
TOTALIZED_INTERVAL = timedelta(minutes=1)
FINAL_RECENT_INTERVAL = timedelta(minutes=15)
FINAL_SETTLED_INTERVAL = timedelta(hours=6)
BLOCK_INTERVAL = timedelta(minutes=10)
ERROR_BACKOFF_START = timedelta(seconds=30)
ERROR_BACKOFF_CAP = timedelta(minutes=5)
FINAL_RECENT_DAYS = 3


def next_interval(stages: dict, errors: dict, blocked: bool, now: datetime, failures: int = 0) -> timedelta:
    """How long to wait before the next cycle, from the round-2 stage TSE reports and the Brasilia calendar. Pure, so it replays in tests."""
    if blocked:
        return BLOCK_INTERVAL
    today = now.astimezone(BRASILIA).date()
    stage = stages.get(2)
    if failures and errors and stage in (None, "unknown"):
        return min(ERROR_BACKOFF_START * (2 ** (failures - 1)), ERROR_BACKOFF_CAP)
    if stage == "counting":
        return COUNTING_INTERVAL
    if stage == "totalized":
        return TOTALIZED_INTERVAL
    if stage == "final":
        return FINAL_RECENT_INTERVAL if today <= ROUND2_VOTING_DAY + timedelta(days=FINAL_RECENT_DAYS) else FINAL_SETTLED_INTERVAL
    if today == ROUND2_VOTING_DAY:
        return ELECTION_DAY_PROBE_INTERVAL
    if today == ROUND2_VOTING_DAY - timedelta(days=1):
        return DAY_BEFORE_INTERVAL
    if today < ROUND2_VOTING_DAY:
        return PRE_ELECTION_INTERVAL
    return DAY_BEFORE_INTERVAL                                   # past the runoff day with nothing counted: keep looking, restrained


def _jitter(interval: timedelta) -> timedelta:
    return interval * random.uniform(0.9, 1.1)


async def refresh_once(failures: int = 0) -> tuple[timedelta, int]:
    """One cycle off the event loop. Returns (wait before the next cycle, consecutive failures). A failure is logged, never fatal."""
    now = datetime.now(timezone.utc)
    try:
        status = await asyncio.to_thread(build_and_write_all)
    except Exception:
        logger.exception("Brazil results sweep failed")
        failures += 1
        return min(ERROR_BACKOFF_START * (2 ** (failures - 1)), ERROR_BACKOFF_CAP), failures
    failed = bool(status["errors"]) and not status["wrote"] and all(s in (None, "unknown") for s in status["stages"].values())
    failures = failures + 1 if failed else 0
    return next_interval(status["stages"], status["errors"], status["blocked"], now, failures), failures


async def run_forever() -> None:
    """Long-running loop; schedule with asyncio.create_task(run_forever()) at startup."""
    failures = 0
    while True:
        interval, failures = await refresh_once(failures)
        await asyncio.sleep(_jitter(interval).total_seconds())
