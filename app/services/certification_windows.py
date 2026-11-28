"""Per-state certification (canvass) deadlines for the 2026 general election,
loaded from ingestion/election_index_us_2026.csv (refreshed by
ingestion/sync_election_index.py from the Global Election Index, which cites
the governing statute for each state).

Used by live_updater to time each race's one-time "final check": instead of
a flat 30 days after election day for every state, a race whose state has a
known legal canvass deadline is final-checked shortly after that deadline
(e.g. Arizona's state canvass by Nov 23, 2026 -- A.R.S. 16-648), so a state
that certifies in ~2 weeks isn't left unchecked for 30 days and a state that
takes longer isn't checked before its count can possibly be final.

Only the Nov 3, 2026 general is covered; any other race (primaries,
specials, other dates) returns None and the caller keeps its flat default.
"""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

CSV_PATH = Path(__file__).resolve().parent.parent.parent / "ingestion" / "election_index_us_2026.csv"
GENERAL_DATE = date(2026, 11, 3)
# Time after the legal deadline before the final check runs, so the source
# has actually published its certified numbers.
GRACE = timedelta(days=1)


@lru_cache(maxsize=1)
def _deadlines_by_state() -> dict[str, datetime]:
    """Latest `final_by` across a state's races (House/Senate/Governor can
    certify on different days; the final check covers the whole state)."""
    out: dict[str, datetime] = {}
    try:
        with open(CSV_PATH, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                raw = row.get("final_by_utc") or ""
                if not raw:
                    continue
                dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                prior = out.get(row["state_abbr"])
                if prior is None or dt > prior:
                    out[row["state_abbr"]] = dt
    except FileNotFoundError:
        return {}
    return out


def final_check_due_at(state_abbr: str | None, election_date: date) -> datetime | None:
    """When this race's one-time final check is due, or None when there's no
    known legal deadline for it (caller falls back to its flat default)."""
    if state_abbr is None or election_date != GENERAL_DATE:
        return None
    deadline = _deadlines_by_state().get(state_abbr)
    return deadline + GRACE if deadline is not None else None


def reload() -> None:
    """Tests / after re-running the sync script."""
    _deadlines_by_state.cache_clear()
