"""Watches for Alaska's ranked-choice tabulation and loads it the moment the Division of Elections posts it.

Alaska runs the tabulation about a week after the general election and posts one "RCV Detailed Report" per contest (see alaska_rcv_client). Until then the report answers 404 and nothing changes: the
race keeps showing first-choice returns with its Too Early / RCV-pending label. A race is checked until its OFFICIAL report is loaded (the unofficial one is replaced when the certified one appears).
Same self-rescheduling loop pattern as the other recurring jobs; started from app/main.py.
"""
from __future__ import annotations

import asyncio
import logging

from app.db import SessionLocal
from app.models.election import ResultSnapshot
from ingestion import load_ak_rcv

logger = logging.getLogger(__name__)
CHECK_INTERVAL_SECONDS = 20 * 60
OFFICES = ("HOUSE", "SENATE")


def _official_loaded(office: str) -> bool:
    db = SessionLocal()
    try:
        race = load_ak_rcv.find_race(db, office)
        if race is None or not race.is_rcv:
            return False
        return db.query(ResultSnapshot.id).filter(ResultSnapshot.race_id == race.id, ResultSnapshot.round_number.isnot(None), ResultSnapshot.is_final.is_(True)).first() is not None
    finally:
        db.close()


async def check_once(broadcast) -> list[dict]:
    loaded = []
    for office in OFFICES:
        if await asyncio.to_thread(_official_loaded, office):
            continue
        try:
            summary = await load_ak_rcv.sync(office)
        except Exception:                                  # an unmatched name or a malformed report must be seen, not retried silently forever
            logger.exception("Alaska %s RCV report could not be loaded", office)
            continue
        if summary:
            logger.info("Alaska %s RCV tabulation loaded: %s", office, summary)
            loaded.append(summary)
            await broadcast({"type": "race_update", "race_id": summary["race_id"]})
    return loaded


async def run_forever(broadcast) -> None:
    while True:
        try:
            await check_once(broadcast)
        except Exception:
            logger.exception("Alaska RCV check failed")
        await asyncio.sleep(CHECK_INTERVAL_SECONDS)
