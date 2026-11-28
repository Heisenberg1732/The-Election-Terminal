"""Supervised public Spain results polling; independent of polling surveys."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from app.services import spain_client, spain_live_client
from app.services.job_registry import jobs

logger = logging.getLogger(__name__)


def refresh_interval(now):
    close = max(p.close_et for p in spain_client.poll_closes_et())
    if close - timedelta(hours=2) <= now <= close + timedelta(days=2):
        return 30
    if close < now <= close + timedelta(days=21):
        return 300
    return 3600


async def run_forever(on_change=None):
    while True:
        error = None
        try:
            changed = await jobs.to_thread('spain_results',spain_live_client.refresh)
            if changed and on_change:
                await on_change({'type':'spain_results_update'})
        except Exception as exc:
            error = exc
            logger.exception('Spain public results refresh failed; retaining last good returns')
        interval = refresh_interval(datetime.now(timezone.utc))
        jobs.beat('spain_results',error=error,next_in_seconds=interval)
        await asyncio.sleep(interval)
