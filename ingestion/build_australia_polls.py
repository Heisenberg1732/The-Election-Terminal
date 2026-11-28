"""Builds app/static/data/australia_polls.json from real, sourced Wikipedia
polling for the November 28, 2026 Victorian state election (see
app/services/australia_polling_client.py for the source and which columns are
kept). Same shape as serbia_polls.json: every poll, plus an unweighted mean per
party over the polls in the last AVERAGE_WINDOW_DAYS before the newest poll.

Usage:
  python -m ingestion.build_australia_polls
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from app.services import australia_polling_client as client
from ingestion.atomic_write import atomic_write_json
from ingestion import australia_parties as parties

STATIC_DATA_DIR = Path("app/static/data")
AVERAGE_WINDOW_DAYS = 60
COLORS = {"ALP": parties.COLORS["ALP"], "COAL": parties.COLORS["LP"], "GRN": parties.COLORS["GRN"], "ONP": parties.COLORS["ON"]}
FULL_NAMES = {"ALP": "Victorian Labor Party", "COAL": "Liberal–National Coalition", "GRN": "Victorian Greens", "ONP": "Pauline Hanson's One Nation"}


def _poll_json(poll: client.VictoriaPoll) -> dict:
    return {
        "pollster": poll.pollster,
        "fieldDate": poll.field_date.isoformat() if poll.field_date else None,
        "fieldDateRaw": poll.field_date_raw,
        "sampleSize": poll.sample_size,
        "partyPct": {client.PARTY_LABELS[k]: v for k, v in poll.party_pct.items()},
        "sourceUrl": poll.source_url,
    }


def build_from_polls(polls: list[client.VictoriaPoll]) -> dict:
    polls = sorted((p for p in polls if p.field_date), key=lambda p: p.field_date, reverse=True)
    newest = max((p.field_date for p in polls), default=None)
    window = [p for p in polls if newest and p.field_date >= newest - timedelta(days=AVERAGE_WINDOW_DAYS)]
    sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    for poll in window:
        for key, pct in poll.party_pct.items():
            sums[key] = sums.get(key, 0.0) + pct
            counts[key] = counts.get(key, 0) + 1
    averaged = [
        {
            "party": client.PARTY_LABELS[k], "fullName": FULL_NAMES[k], "avgPct": round(sums[k] / counts[k], 2),
            "pollCount": counts[k], "color": COLORS[k], "photo": None,
        }
        for k in sums
    ]
    averaged.sort(key=lambda a: -a["avgPct"])
    return {
        "election": "2026 Victorian state election",
        "electionDate": "2026-11-28",
        "averaged": averaged,
        "averageWindow": {"days": AVERAGE_WINDOW_DAYS, "nPolls": len(window)},
        "polls": [_poll_json(p) for p in polls],
    }


def main() -> None:
    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    polls = client.fetch_and_parse()
    if not polls:
        print("no polls parsed; leaving australia_polls.json as it is")
        return
    data = build_from_polls(polls)
    atomic_write_json(STATIC_DATA_DIR / "australia_polls.json", data)           # a reader never sees a half-written file; the previous file stays if this fails
    print(f"Wrote australia_polls.json ({len(data['polls'])} polls, {len(data['averaged'])} parties)")


if __name__ == "__main__":
    main()
