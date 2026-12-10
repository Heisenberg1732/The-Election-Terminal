"""Plain-language summaries of the 2026 ballot measures: what the measure is about, what a Yes vote would do, and what a No vote would do.

Each summary is written from the measure's own ballot wording or title on file (Office.description / Office.title) and kept in ingestion/ballot_measure_summaries.json, keyed "STATE|ballot identifier"
(the same identifier as Office.district). A state that numbers its measures afresh for each election (Alabama and Louisiana's May and November amendments, Kansas's August and November
amendment, North Dakota's June and November Measure 1) keys them "STATE|identifier|YYYY-MM-DD" instead: once any dated entry exists for an identifier, only the entry for the race's own
election date is used, so one election's wording is never shown for another's. A measure with no summary on file simply has none: nothing is guessed. The file is re-read when it changes.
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


def summary_for(state_abbr: str | None, ballot_id: str | None, election_date=None) -> dict | None:
    """{"about", "yes", "no"} for one measure, or None when there is no summary on file."""
    if not state_abbr or not ballot_id:
        return None
    data = _load()
    base = f"{state_abbr}|{ballot_id}"
    day = election_date.isoformat() if hasattr(election_date, "isoformat") else (str(election_date) if election_date else "")
    entry = data.get(f"{base}|{day}") if day else None
    if entry is None and not any(k.startswith(base + "|") for k in data):
        entry = data.get(base)
    if not entry or not all(entry.get(k) for k in ("about", "yes", "no")):
        return None
    return {"about": entry["about"], "yes": entry["yes"], "no": entry["no"]}
