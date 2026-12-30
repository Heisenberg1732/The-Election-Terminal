"""Looks at Wikipedia every few hours (so at least once a day, whatever one failed read) for people who have declared (or dropped out) and brings every upcoming
candidate list up to date: the world presidential lists, the upcoming U.S. Senate, governor, House and statewide races in the database (with the people the owner
has confirmed, ingestion/declared_candidates_confirmed.json, and the Senate roster's word on who now holds a seat), the city mayoral races still to come (declared_candidates_city), and the 2028 presidential lists. A failed read
changes nothing and is retried next time. Runs on the server, so its own database and data files stay current without a publish.

What every run found is kept in data/declared_candidates_status.json (last run, last success of each job, every change of the past 14 days), so "did it look today?"
has an answer without reading logs."""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.services import declared_candidates_city, declared_candidates_us, declared_candidates_world
from ingestion.atomic_write import atomic_write_json

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
STATUS_PATH = ROOT / "data" / "declared_candidates_status.json"
INTERVAL = timedelta(hours=3)
KEEP = timedelta(days=14)
JOBS = (("world lists", declared_candidates_world.sync),
        ("U.S. races", declared_candidates_us.sync_races),
        ("city mayors", declared_candidates_city.sync),
        ("2028 presidential lists", declared_candidates_us.sync_president))


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def run_once(*, jobs=JOBS, status_path: Path = STATUS_PATH, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    status = _read(status_path)
    held = status.get("jobs", {})
    cutoff = (now - KEEP).isoformat()
    recent = [c for c in status.get("changes", []) if c.get("at", "") >= cutoff]
    results = {}
    for name, job in jobs:
        before = held.get(name, {})
        try:
            changes = job()
        except Exception as exc:
            logger.exception("Declared candidates: the %s were not refreshed", name)
            results[name] = {"ok": False, "lastRun": now.isoformat(), "lastSuccess": before.get("lastSuccess"), "error": f"{type(exc).__name__}: {exc}"[:300]}
            continue
        for change in changes:
            logger.info("Declared candidates (%s): %s", name, change)
            recent.append({"at": now.isoformat(), "job": name, "change": change})
        results[name] = {"ok": True, "lastRun": now.isoformat(), "lastSuccess": now.isoformat(), "error": None}
    try:
        atomic_write_json(status_path, {"lastRun": now.isoformat(), "intervalHours": INTERVAL.total_seconds() / 3600, "jobs": results, "changes": recent})
    except OSError:
        logger.exception("Declared candidates: the status file could not be written")
    return results


async def run_forever() -> None:
    while True:
        await asyncio.to_thread(run_once)
        await asyncio.sleep(INTERVAL.total_seconds())
