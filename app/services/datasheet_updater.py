"""Keeps the Datasheet PDF (data/datasheet.pdf, see app/services/datasheet_pdf.py) fresh:
built at start-up when missing or older than REBUILD_AFTER, then rebuilt every
REBUILD_AFTER. The build is a separate process (about 1.5 minutes of CPU) so the web
server stays responsive while it runs; the new file replaces the old one atomically.
"""
from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

from app.services.datasheet_pdf import OUTPUT

logger = logging.getLogger(__name__)

REBUILD_AFTER = timedelta(hours=6)
ROOT = Path(__file__).resolve().parent.parent.parent


def _stale() -> bool:
    return not OUTPUT.exists() or time.time() - OUTPUT.stat().st_mtime > REBUILD_AFTER.total_seconds()


def _build() -> None:
    result = subprocess.run([sys.executable, "-X", "utf8", "-m", "ingestion.build_datasheet"], cwd=ROOT, capture_output=True, text=True, timeout=1800)
    if result.returncode != 0:
        logger.error("Datasheet build failed: %s", result.stderr[-800:])
    else:
        logger.info("Datasheet built: %s", result.stdout.strip()[-200:])


async def run_forever() -> None:
    while True:
        try:
            if _stale():
                await asyncio.to_thread(_build)
        except Exception:
            logger.exception("Datasheet refresh failed")
        await asyncio.sleep(timedelta(minutes=30).total_seconds())
