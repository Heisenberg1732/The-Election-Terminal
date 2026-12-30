"""Builds app/static/data/serbia_polls.json from real, sourced Wikipedia
polling for Serbia's 2026 parliamentary election (see
app/services/serbia_polling_client.py for the source and which columns are
kept). Same shape as spain_polls.json: every poll, plus an unweighted mean per
list over the polls in the last AVERAGE_WINDOW_DAYS before the newest poll, with
each list's short name, colour, leader and leader photo from
ingestion/serbia_lists.py.

Usage:
  python -m ingestion.build_serbia_polls
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from app.services import serbia_polling_client as client
from ingestion.atomic_write import atomic_write_json
from ingestion.serbia_lists import LISTS_2026

STATIC_DATA_DIR = Path("app/static/data")
AVERAGE_WINDOW_DAYS = 60
_BY_NUMBER = {item["number"]: item for item in LISTS_2026}


def _poll_json(poll: client.SerbiaPoll) -> dict:
    return {
        "pollster": poll.pollster,
        "fieldDate": poll.field_date.isoformat() if poll.field_date else None,
        "fieldDateRaw": poll.field_date_raw,
        "sampleSize": poll.sample_size,
        # keyed by the list's short name, as the polls pages draw them
        "partyPct": {_BY_NUMBER[n]["short"]: v for n, v in poll.list_pct.items()},
        "sourceUrl": poll.source_url,
    }


def build_from_polls(polls: list[client.SerbiaPoll]) -> dict:
    polls = sorted((p for p in polls if p.field_date), key=lambda p: p.field_date, reverse=True)
    newest = max((p.field_date for p in polls if p.field_date), default=None)
    window = [p for p in polls if newest and p.field_date and p.field_date >= newest - timedelta(days=AVERAGE_WINDOW_DAYS)]
    sums: dict[int, float] = {}
    counts: dict[int, int] = {}
    for poll in window:
        for number, pct in poll.list_pct.items():
            sums[number] = sums.get(number, 0.0) + pct
            counts[number] = counts.get(number, 0) + 1
    averaged = [
        {
            "party": _BY_NUMBER[n]["short"],
            "listNumber": n,
            "fullName": _BY_NUMBER[n]["name"],
            "avgPct": round(sums[n] / counts[n], 2),
            "pollCount": counts[n],
            "color": _BY_NUMBER[n]["color"],
            "leader": _BY_NUMBER[n]["leader"],
            "photo": _BY_NUMBER[n]["photo"],
        }
        for n in sums
    ]
    averaged.sort(key=lambda a: -a["avgPct"])
    return {
        "averaged": averaged,
        "averageWindow": {"days": AVERAGE_WINDOW_DAYS, "nPolls": len(window)},
        "polls": [_poll_json(p) for p in polls],
    }


def main() -> None:
    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    polls = client.fetch_and_parse()
    if not polls:
        raise RuntimeError("no Serbian polls could be read (page unreachable, or its table has changed): keeping the file already there")
    data = build_from_polls(polls)
    atomic_write_json(STATIC_DATA_DIR / "serbia_polls.json", data)           # a reader never sees a half-written file; the previous file stays if this fails
    print(f"Wrote serbia_polls.json ({len(data['polls'])} polls, {len(data['averaged'])} lists)")


if __name__ == "__main__":
    main()
