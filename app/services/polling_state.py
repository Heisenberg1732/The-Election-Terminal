"""Per-source progress of the polling collector, kept across restarts (improvements.txt, worldwide poll collection reform, section 5).

One record per polling source: when it is next due, when it was last attempted, last succeeded and last CHANGED, how many attempts in a row have failed, the page revisions that were fetched and
the ones actually accepted (a parser failure leaves the newest revision fetched-but-not-accepted, so it stays retryable), the digest of what was last published, and a dataset revision that
only advances when the published data really changed. "Checked and nothing new" is a success that moves `last_success_at` and not `last_changed_at`; a failed check or a failed parse moves
neither. A small JSON file under data/, written atomically; every method is safe to call from several worker threads.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from ingestion.atomic_write import atomic_write_json

STATE_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "polling_state.json"

DEFAULTS = {
    "next_due_at": None, "last_attempt_at": None, "last_success_at": None, "last_changed_at": None, "last_check_at": None,
    "failure_streak": 0, "last_error": None, "parse_status": None,
    "fetched_revisions": {}, "accepted_revisions": {}, "output_digest": None, "dataset_revision": 0, "rejected_rows": 0, "builds": 0, "checks": 0,
    "last_build_at": None, "latest_field_date": None, "us_pages": {}, "us_sources": {},
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class PollingState:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or STATE_PATH
        self._lock = threading.RLock()
        self._data: dict[str, dict] | None = None

    def _load(self) -> dict[str, dict]:
        if self._data is None:
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8")).get("sources", {})
            except (OSError, ValueError):
                self._data = {}
        return self._data

    def get(self, key: str) -> dict:
        with self._lock:
            record = self._load().get(key, {})
            return {**DEFAULTS, **{k: (dict(v) if isinstance(v, dict) else v) for k, v in record.items()}}

    def update(self, key: str, **fields) -> dict:
        with self._lock:
            data = self._load()
            record = {**DEFAULTS, **data.get(key, {})}
            record.update(fields)
            data[key] = record
            atomic_write_json(self.path, {"sources": data})
            return dict(record)

    def all(self) -> dict[str, dict]:
        with self._lock:
            return {key: {**DEFAULTS, **record} for key, record in self._load().items()}

    def is_due(self, key: str, now: datetime) -> bool:
        due = parse_iso(self.get(key)["next_due_at"])
        return due is None or due <= now
