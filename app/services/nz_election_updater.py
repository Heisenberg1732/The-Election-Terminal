"""Recurring refresh for app/static/data/nz_election_results.json (see
ingestion/build_nz_election_results.py's own module docstring) -- same
real 2h cadence and reasoning as brazil_polls_updater.py/israel_polls_
updater.py's own (a real poll release is a discrete, infrequent event,
not a running tally -- this stays true right up to 7 November 2026;
real electorate-night counting/results are out of scope for this loop
until this app has a real electorate boundary source to attach them to,
see nz_election_client.py's own module docstring).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from ingestion.build_nz_election_results import main as build_and_write

logger = logging.getLogger(__name__)

REFRESH_INTERVAL = timedelta(hours=2)


async def run_forever() -> None:
    while True:
        try:
            # build_and_write is synchronous -- it does real blocking
            # network fetches (httpx.get with real multi-minute timeouts
            # for the boundary pull) and real file writes. Calling it
            # directly here used to run all of that ON the event loop,
            # so nothing else this process serves (live US results,
            # remote-display heartbeats/pongs, any other request) could
            # make progress for the real duration of each refresh --
            # confirmed-live bug (code-bug review, 2026-10-05, B03). Same
            # real asyncio.to_thread fix brazil_results_updater.refresh_once
            # already uses for its own synchronous build call.
            await asyncio.to_thread(build_and_write)
        except Exception:
            logger.exception("New Zealand election data refresh failed")
        await asyncio.sleep(REFRESH_INTERVAL.total_seconds())
