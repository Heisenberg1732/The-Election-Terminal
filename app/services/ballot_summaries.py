"""Plain-language summaries of the 2026 ballot measures: what the measure is about, what a Yes vote would do, and what a No vote would do.

Each summary is written from the measure's own ballot wording or title on file (Office.description / Office.title) and kept in ingestion/ballot_measure_summaries.json, keyed "STATE|ballot identifier"
(the same identifier as Office.district). A measure with no summary on file simply has none: nothing is guessed. The file is re-read when it changes.
"""
from __future__ import annotations

import json
from pathlib import Path

SUMMARIES_PATH = Path(__file__).resolve().parent.parent.parent / "ingestion" / "ballot_measure_summaries.json"

_cache: tuple[int, dict] | None = None


def _load() -> dict:
    global _cache
    try:
        stamp = SUMMARIES_PATH.stat().st_mtime_ns
    except OSError:
        return {}
    if _cache is None or _cache[0] != stamp:
        try:
            _cache = (stamp, json.loads(SUMMARIES_PATH.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return {}
    return _cache[1]


def summary_for(state_abbr: str | None, ballot_id: str | None) -> dict | None:
    """{"about", "yes", "no"} for one measure, or None when there is no summary on file."""
    if not state_abbr or not ballot_id:
        return None
    entry = _load().get(f"{state_abbr}|{ballot_id}")
    if not entry or not all(entry.get(k) for k in ("about", "yes", "no")):
        return None
    return {"about": entry["about"], "yes": entry["yes"], "no": entry["no"]}
