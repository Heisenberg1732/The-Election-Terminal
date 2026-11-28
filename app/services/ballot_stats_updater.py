"""Recurring background refresh for the two live, external "extended
ballot count" stats routes_map.py nets against the live precinct-ratio
estimate -- California's Alameda County unprocessed-ballots page and
Washington's statewide ballot-return dashboard (see routes_map.py's
_ca_outstanding_ballots/_wa_ballot_return_stats docstrings).

Previously each cache refreshed itself synchronously, inline, inside the
request handler the moment its 5-minute TTL expired -- a 15-second httpx
timeout (and, for Washington, two sequential 15-second-timeout requests)
sitting directly in a results endpoint's critical path. Moved here so a
results request only ever reads the last successfully fetched value
(routes_map._ca_outstanding_ballots/_wa_ballot_return_stats, now pure
cache reads) while this loop does the actual fetching on its own schedule,
same self-rescheduling asyncio.create_task pattern as every other
*_updater.py in this app (see us_senate_balance_updater.py).

Same cadence as the old inline TTL (5 minutes) so neither figure goes
staler than it did before this change -- routes_map's own *_STALE_AFTER_
SECONDS constants (6x this interval) are what decide when a request
should stop trusting a cache this loop has failed to refresh for a while,
not this module.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from app.api import routes_map

logger = logging.getLogger(__name__)

REFRESH_INTERVAL = timedelta(minutes=5)


async def run_forever() -> None:
    while True:
        # Each state's own fetch is independent (own try/except) so a
        # Washington dashboard timeout never delays or skips California's
        # refresh this cycle, or vice versa -- "bounded refresh concurrency,
        # backoff and a single refresh per cache key," one key at a time,
        # not run concurrently against each other either (no real need to:
        # two sequential 15s-timeout fetches worst-case is still far under
        # this loop's own 5-minute cadence).
        try:
            await asyncio.to_thread(routes_map._refresh_ca_outstanding_ballots)
        except Exception:
            logger.exception("California outstanding-ballots refresh failed")
        try:
            await asyncio.to_thread(routes_map._refresh_wa_ballot_return_stats)
        except Exception:
            logger.exception("Washington ballot-return-stats refresh failed")
        await asyncio.sleep(REFRESH_INTERVAL.total_seconds())
