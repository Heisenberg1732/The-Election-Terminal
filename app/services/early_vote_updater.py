"""The Early Voting Map's daily refresh loop is the collector in app/services/early_vote_collector.py (per-source clocks, retries of only what failed, history, JobRegistry health). This module keeps
the name main.py spawns."""
from __future__ import annotations

from app.services.early_vote_collector import collector


async def run_forever() -> None:
    await collector.run_forever()
