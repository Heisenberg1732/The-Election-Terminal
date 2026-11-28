"""Refresh verified Michigan municipal feeds in a separate process, never in map requests."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

from app.services.job_registry import jobs

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "data/michigan_municipal_report.json"
logger = logging.getLogger(__name__)


def interval_seconds(now=None):
    now = now or datetime.now(ZoneInfo("America/Detroit"))
    election = now.replace(month=11, day=3, hour=20, minute=0, second=0, microsecond=0, year=2026)
    if election <= now < election + timedelta(days=2):
        return 60
    return 3600 if now < election + timedelta(days=45) else 86400


async def run_once(broadcast=None):
    before = json.loads(REPORT.read_text(encoding="utf-8")).get("checkedAt") if REPORT.exists() else None
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
    process = await asyncio.create_subprocess_exec(sys.executable, "-B", "-m", "ingestion.michigan_municipal", cwd=str(ROOT), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **kwargs)
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=300)
    except BaseException:
        if process.returncode is None:
            process.terminate()
            await process.wait()
        raise
    if process.returncode:
        logger.warning("Michigan municipal refresh incomplete: %s %s", stdout.decode(errors="replace")[-1800:], stderr.decode(errors="replace")[-500:])
    report = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else {}
    # A lock-skipped invocation must not rebroadcast an older run's changes.
    changed = report.get("races", []) if b"already_running" not in stdout and report.get("checkedAt") != before else []
    report["workerFailed"] = bool(process.returncode)
    if changed and broadcast:
        await broadcast({"type": "municipal_results_update", "state_fips": "26", "race_ids": changed})
    return report


async def run_forever(broadcast=None):
    await asyncio.sleep(20)  # let startup and geometry warmup finish first
    while True:
        report = await run_once(broadcast)
        interval = interval_seconds()
        failed = [s for s in report.get("sources", []) if s.get("status") == "failed"]
        jobs.beat("michigan_municipal", next_in_seconds=interval, error=RuntimeError(f"{len(failed)} county sources failed; see municipal report") if failed or report.get("workerFailed") else None)
        await asyncio.sleep(interval)
