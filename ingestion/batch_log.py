"""Counts the separate batches of votes a live contest has received, for the Too Early / Too Close to Call label (app/services/call_characterization.py).

A country feed that publishes only the latest cumulative count has no history of its own, so each refresh records a fingerprint of the count it saw; a refresh whose count differs
from every earlier one is a new batch. The log is replay/audit state kept beside the call ledgers, never served to browsers, and a missing or damaged file just starts the count
again at one batch (an undercount only ever keeps a contest at "too early", never calls anything).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from ingestion.atomic_write import atomic_write_json

STATE_DIR = Path(__file__).resolve().parent.parent / "data" / "country_calls"
MAX_ENTRIES = 500


def record_batch(name: str, fingerprint: str, *, state_dir: Path | None = None, now: datetime | None = None) -> int:
    """Notes the count `fingerprint` (e.g. 'processed stations:valid ballots') for the contest `name` and returns how many distinct batches the contest has now shown."""
    state_dir = state_dir or STATE_DIR
    path = state_dir / f"{name}_batches.json"
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))["batches"]
    except (OSError, ValueError, KeyError, TypeError):
        entries = []
    if not any(e.get("fingerprint") == fingerprint for e in entries):
        entries.append({"fingerprint": fingerprint, "at": (now or datetime.now(timezone.utc)).isoformat()})
        del entries[:-MAX_ENTRIES]
        state_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(path, {"batches": entries})
    return len(entries)
