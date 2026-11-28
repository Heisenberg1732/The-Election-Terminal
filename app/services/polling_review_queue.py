"""The polls the collector would not decide on its own: an uncertain survey match (same date, a pollster label that might be the same organisation or the same fieldwork) waits here with its
evidence instead of being inserted twice or silently dropped (improvements.txt, worldwide poll collection reform, section 6). A small JSON file under data/, written atomically; an item is
recorded once however many times the same release is seen again. Nothing here changes a stored poll."""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from ingestion.atomic_write import atomic_write_json

QUEUE_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "polling_review_queue.json"
_LOCK = threading.Lock()


def load(path: Path | None = None) -> list[dict]:
    path = path or QUEUE_PATH
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("items", [])
    except (OSError, ValueError):
        return []


def add(items: list[dict], path: Path | None = None) -> int:
    """Records the new items (by id) and returns how many were new."""
    if not items:
        return 0
    path = path or QUEUE_PATH
    with _LOCK:
        known = load(path)
        seen = {item["id"] for item in known}
        fresh = [dict(item, queued_at=datetime.now(timezone.utc).isoformat()) for item in items if item["id"] not in seen]
        if fresh:
            atomic_write_json(path, {"items": known + fresh})
        return len(fresh)
